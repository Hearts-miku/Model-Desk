"""Installed as a ComfyUI custom node; GPU changes run on its prompt worker."""
import threading
import gc
import hashlib
import weakref
import functools
import ctypes
import logging
import sys
import json
from contextlib import contextmanager, nullcontext
from pathlib import Path
import execution
from aiohttp import web
from server import PromptServer
import comfy.model_management as mm
import folder_paths

_models = {}
_lock = threading.RLock()

# Qwen speed and opt-in stage release are restricted to measured BF16 flows.
# Stage release is optional; speed mode keeps normal model residency.
_STAGED_FILES = {'qwen_image_2.1_bf16.safetensors'}
_stage_local = threading.local()
_original_load_models_gpu = mm.load_models_gpu


def _stage_enabled(prompt):
    return (not any(n.get('class_type', '').startswith('ModelDesk') for n in prompt.values())
            and any(n.get('class_type') == 'UNETLoader' and
                    n.get('inputs', {}).get('unet_name') in _STAGED_FILES for n in prompt.values())
            and all(n.get('inputs', {}).get('unet_name') in _STAGED_FILES
                    for n in prompt.values() if n.get('class_type') == 'UNETLoader'))


def _ltx_generation(prompt):
    return (not any(n.get('class_type', '').startswith('ModelDesk') for n in prompt.values())
            and {n.get('inputs', {}).get('unet_name') for n in prompt.values()
                 if n.get('class_type') == 'UNETLoader'} == {'ltx-2.5-22b-distilled-transformer-bf16.safetensors'})


def _qwen_mode(path=None):
    return _performance_mode('qwen_mode', 'speed', ('standard', 'speed', 'low_memory'), path)


def _ltx_mode(path=None):
    return _performance_mode('ltx_mode', 'standard', ('standard', 'low_memory'), path)


def _performance_mode(key, default, allowed, path):
    if path is None:
        source = Path(__file__).resolve()
        root = source.parents[1] if source.parent.name == 'manager' else source.parents[4]
        path = root / 'configs/comfyui-performance.json'
    try:
        config = json.loads(Path(path).read_text(encoding='utf-8-sig'))
        mode = config.get(key, default)
        if mode not in allowed:
            raise ValueError(key + ' must be one of ' + ', '.join(allowed))
        return mode
    except FileNotFoundError:
        return default
    except (OSError, ValueError, AttributeError) as exc:
        logging.warning('Model Desk performance config invalid; using standard mode: %s', exc)
        return 'standard'


@functools.wraps(_original_load_models_gpu)
def _load_models_staged(models, *args, **kwargs):
    state = getattr(_stage_local, 'ids', None)
    if state is None:
        return _original_load_models_gpu(models, *args, **kwargs)
    models = list(models)
    requested = {}
    pending = list(models)
    while pending:
        patcher = pending.pop()
        if id(patcher) in requested:
            continue
        requested[id(patcher)] = patcher
        pending.extend(patcher.model_patches_models())
    keep = {p.clone_base_uuid for p in requested.values()}
    # Never unload an unrelated model: only consider components requested in
    # this prompt, excluding the full dependency family of the next stage.
    for loaded in list(mm.current_loaded_models):
        patcher = loaded.model
        if patcher is not None and patcher.clone_base_uuid in state and patcher.clone_base_uuid not in keep:
            mm.unload_model_and_clones(patcher, unload_additional_models=False)
    state.update(keep)
    return _original_load_models_gpu(models, *args, **kwargs)


mm.load_models_gpu = _load_models_staged


class _PowerThrottlingState(ctypes.Structure):
    _fields_ = [('Version', ctypes.c_uint32), ('ControlMask', ctypes.c_uint32), ('StateMask', ctypes.c_uint32)]


@functools.lru_cache(maxsize=1)
def _qos_api():
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.GetCurrentThread.argtypes = []
    kernel.GetCurrentThread.restype = ctypes.c_void_p
    for name in ('GetThreadInformation', 'SetThreadInformation'):
        fn = getattr(kernel, name)
        fn.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p, ctypes.c_uint32]
        fn.restype = ctypes.c_int
    return kernel


@contextmanager
def _high_qos():
    """Same thread-scoped policy validated for the Windows LLM backend."""
    kernel = previous = None
    if sys.platform == 'win32':
        try:
            candidate = _qos_api()
            handle = candidate.GetCurrentThread()
            state = _PowerThrottlingState(1, 0, 0)
            if not candidate.GetThreadInformation(handle, 3, ctypes.byref(state), ctypes.sizeof(state)):
                raise ctypes.WinError(ctypes.get_last_error())
            desired = _PowerThrottlingState(state.Version, state.ControlMask | 1, state.StateMask & ~1)
            if not candidate.SetThreadInformation(handle, 3, ctypes.byref(desired), ctypes.sizeof(desired)):
                raise ctypes.WinError(ctypes.get_last_error())
            kernel, previous = candidate, state
        except (AttributeError, OSError) as exc:
            logging.warning('Model Desk cannot request generation-thread HighQoS: %s', exc)
    try:
        yield
    finally:
        if kernel is not None and previous is not None:
            if not kernel.SetThreadInformation(handle, 3, ctypes.byref(previous), ctypes.sizeof(previous)):
                logging.warning('Model Desk cannot restore generation-thread QoS: %s', ctypes.get_last_error())


@PromptServer.instance.routes.get('/modeldesk/files')
async def files(request):
    return web.json_response({kind: {name: folder_paths.get_full_path(kind, name)
        for name in folder_paths.get_filename_list(kind)}
        for kind in ('diffusion_models', 'text_encoders', 'vae', 'latent_upscale_models')})


@PromptServer.instance.routes.get('/modeldesk/models')
async def status(request):
    with _lock:
        live = dict(_models)
        observed = [r() for r in _observed if r() is not None]
        if observed:
            live[_ltx_id()] = list({p.clone_base_uuid: p for p in live.get(_ltx_id(), []) + observed}.values())
        models = [{'id': key, 'components': len(patchers),
                   'gpu_bytes': sum(p.loaded_size() for p in patchers),
                   'weight_bytes': sum(p.model_size() for p in patchers)}
                  for key, patchers in live.items()]
    return web.json_response({'version': 1, 'models': models})


class ModelDeskPreload:
    @classmethod
    def INPUT_TYPES(cls):
        return {'required': {'suite_id': ('STRING',), 'model': ('MODEL',),
                             'clip': ('CLIP',), 'vae': ('VAE',)},
                'optional': {'audio_vae': ('VAE',), 'upscale_model': ('LATENT_UPSCALE_MODEL',)}}
    RETURN_TYPES = ()
    FUNCTION = 'run'
    OUTPUT_NODE = True
    CATEGORY = 'Model Desk'

    @classmethod
    def IS_CHANGED(cls, **kwargs):
        return float('nan')

    def run(self, suite_id, model, clip, vae, audio_vae=None, upscale_model=None):
        patchers = [model, clip.patcher, vae.patcher]
        if audio_vae is not None: patchers.append(audio_vae.patcher)
        if upscale_model is not None: patchers.append(upscale_model)
        # Keep the exact patchers returned by the workflow loaders. Converting
        # dynamic patchers to delegates reconstructs the models (including VAE)
        # and duplicates weights; it also preloads objects the workflow won't use.
        # DynamicVRAM decides residency when these same objects run inference.
        with _lock:
            shared = {p.clone_base_uuid for ps in _models.values() for p in ps}
        try:
            mm.load_models_gpu(patchers, force_full_load=False)
        except Exception:
            for patcher in patchers:
                if patcher.clone_base_uuid not in shared:
                    mm.unload_model_and_clones(patcher)
            mm.soft_empty_cache()
            raise
        with _lock:
            _models[suite_id] = patchers
        return {'ui': {'text': ['Model Desk: components loaded']}}


class ModelDeskUnload:
    @classmethod
    def INPUT_TYPES(cls):
        return {'required': {'suite_id': ('STRING',)}}
    RETURN_TYPES = ()
    FUNCTION = 'run'
    OUTPUT_NODE = True
    CATEGORY = 'Model Desk'

    @classmethod
    def IS_CHANGED(cls, **kwargs):
        return float('nan')

    def run(self, suite_id):
        with _lock:
            patchers = list(_models.get(suite_id, []))
            if suite_id == _ltx_id():
                patchers += [r() for r in _observed if r() is not None]
            # Other managed suites may share the same encoder/VAE instance.
            shared = {p.clone_base_uuid for key, ps in _models.items() if key != suite_id for p in ps}
        # Never hold the registry lock during GPU/CPU transfers: HTTP status
        # runs on the event loop and must remain responsive while unloading.
        for patcher in patchers:
            if patcher.clone_base_uuid not in shared:
                mm.unload_model_and_clones(patcher)
        with _lock:
            _models.pop(suite_id, None)
        if suite_id == _ltx_id():
            for executor in list(_executors):
                _evict_ltx(executor.caches.outputs)
            _observed.clear()
        patchers.clear()
        if 'patcher' in locals(): del patcher
        gc.collect()
        mm.soft_empty_cache()
        return {'ui': {'text': ['Model Desk: model unloaded']}}


NODE_CLASS_MAPPINGS = {'ModelDeskPreload': ModelDeskPreload, 'ModelDeskUnload': ModelDeskUnload}
NODE_DISPLAY_NAME_MAPPINGS = {'ModelDeskPreload': 'Model Desk 启动模型', 'ModelDeskUnload': 'Model Desk 停止模型'}

# Observe real workflow outputs without retaining model weights ourselves.
_executors = weakref.WeakSet()
_observed = []
_LTX_FILES = {
    'ltx-2.5-22b-distilled-transformer-bf16.safetensors',
    'gemma4-12b-with-proj-ltx-2.5-bf16.safetensors',
    'ltx-2.5-video-vae-bf16.safetensors', 'ltx-2.5-audio-vae-bf16.safetensors',
    'ltx-2.5-latent-spatial-upscaler-x2-bf16-1.0.safetensors',
}

def _ltx_id():
    path = str(Path('shared/video/diffusion_models/ltx-2.5-22b-distilled-transformer-bf16.safetensors'))
    return hashlib.sha256(('comfy-suite:' + path).lower().encode()).hexdigest()[:20]

def _ltx_key(value):
    if isinstance(value, str): return value in _LTX_FILES
    if isinstance(value, (tuple, list, frozenset, set)): return any(_ltx_key(v) for v in value)
    return False

def _patchers(value):
    if isinstance(value, (tuple, list)):
        for item in value: yield from _patchers(item)
    elif hasattr(value, 'clone_base_uuid'): yield value
    elif hasattr(value, 'patcher'): yield value.patcher

def _cache_patchers(cache):
    for key, entry in list(getattr(cache, 'cache', {}).items()):
        if _ltx_key(key): yield from _patchers(getattr(entry, 'outputs', entry))
    for child in getattr(cache, 'subcaches', {}).values(): yield from _cache_patchers(child)

def _evict_ltx(cache):
    for key in list(getattr(cache, 'cache', {})):
        if _ltx_key(key):
            del cache.cache[key]
            for attr in ('used_generation', 'timestamps', 'children'):
                getattr(cache, attr, {}).pop(key, None)
    for child in getattr(cache, 'subcaches', {}).values(): _evict_ltx(child)

_original_execute = execution.PromptExecutor.execute

def _execute_and_observe(self, *args, **kwargs):
    _executors.add(self)
    previous_stage = getattr(_stage_local, 'ids', None)
    prompt = args[0] if args else kwargs.get('prompt', {})
    optimized = _stage_enabled(prompt)
    mode = _qwen_mode() if optimized else _ltx_mode() if _ltx_generation(prompt) else 'standard'
    _stage_local.ids = set() if mode == 'low_memory' else None
    try:
        with _high_qos() if mode == 'speed' else nullcontext():
            return _original_execute(self, *args, **kwargs)
    finally:
        _stage_local.ids = previous_stage
        with _lock:
            found = {id(p): p for executor in list(_executors) for p in _cache_patchers(executor.caches.outputs)}
            _observed[:] = [weakref.ref(p) for p in found.values()]

execution.PromptExecutor.execute = _execute_and_observe
