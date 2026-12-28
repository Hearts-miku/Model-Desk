"""Installed as a ComfyUI custom node; GPU changes run on its prompt worker."""
import threading
import gc
import sqlite3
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
        live = _live()
        models = []
        for key, patchers in live.items():
            unique = _exclusive(live, key)
            models.append({'id': key, 'components': len(patchers),
                           'gpu_bytes': sum(_gpu_size(p) for p in unique),
                           'weight_bytes': sum(p.model_size() for p in patchers)})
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
            patchers = _exclusive(_live(), suite_id)
            names = _names.get(suite_id, set())
        for patcher in patchers:
            mm.unload_model_and_clones(patcher, unload_additional_models=False)
        with _lock:
            _models.pop(suite_id, None)
            _observed.pop(suite_id, None)
        for executor in list(_executors):
            _evict(executor.caches.outputs, names)
        patchers.clear()
        if 'patcher' in locals(): del patcher
        gc.collect()
        mm.soft_empty_cache()
        return {'ui': {'text': ['Model Desk: model unloaded']}}


NODE_CLASS_MAPPINGS = {'ModelDeskPreload': ModelDeskPreload, 'ModelDeskUnload': ModelDeskUnload}
NODE_DISPLAY_NAME_MAPPINGS = {'ModelDeskPreload': 'Model Desk 启动模型', 'ModelDeskUnload': 'Model Desk 停止模型'}

# Observe real workflow outputs without retaining model weights ourselves.
_executors = weakref.WeakSet()
_observed = {}
_names = {}


def _catalog():
    # Read the same IDs as the desktop, including external model roots.
    db = Path(__file__).resolve().parents[3] / 'manager.sqlite3'
    owners = {}
    if not db.is_file():
        return {}
    try:
        with sqlite3.connect(db.as_uri() + '?mode=ro', uri=True, timeout=0.2) as conn:
            for mid, payload in conn.execute('SELECT id, payload FROM models'):
                model = json.loads(payload)
                if model.get('backend') == 'comfyui' and not model.get('missing'):
                    for file in model['files']:
                        owners.setdefault(Path(file['path']).name, set()).add(mid)
        conn.close()
    except (sqlite3.Error, ValueError, KeyError):
        logging.exception('Model Desk cannot read model index')
        return {}
    result = {}
    for name, ids in owners.items():
        if len(ids) == 1:
            result.setdefault(next(iter(ids)), set()).add(name)
    return result


def _live():
    live = {k: list(v) for k, v in _models.items()}
    for key, refs in _observed.items():
        for ref in refs:
            p = ref()
            if p is not None:
                live.setdefault(key, []).append(p)
    return live


def _exclusive(live, key):
    shared = {p.clone_base_uuid for k, ps in live.items() if k != key for p in ps}
    return list({p.clone_base_uuid: p for p in live.get(key, [])
                 if p.clone_base_uuid not in shared}.values())


def _gpu_size(p):
    for loaded in list(mm.current_loaded_models):
        current = loaded.model
        if current is not None and current.clone_base_uuid == p.clone_base_uuid:
            if getattr(loaded.device, 'type', 'cpu') not in ('cpu', 'meta'):
                return max(0, current.loaded_size())
    return 0


def _matches(value, names):
    if isinstance(value, str): return value in names
    if isinstance(value, (tuple, list, frozenset, set)): return any(_matches(v, names) for v in value)
    return False

def _patchers(value):
    if isinstance(value, (tuple, list)):
        for item in value: yield from _patchers(item)
    elif hasattr(value, 'clone_base_uuid'): yield value
    elif hasattr(getattr(value, 'patcher', None), 'clone_base_uuid'): yield value.patcher

def _cache_patchers(cache, names):
    for key, entry in list(getattr(cache, 'cache', {}).items()):
        if _matches(key, names): yield from _patchers(getattr(entry, 'outputs', entry))
    for child in getattr(cache, 'subcaches', {}).values(): yield from _cache_patchers(child, names)

def _evict(cache, names):
    for key in list(getattr(cache, 'cache', {})):
        if _matches(key, names):
            del cache.cache[key]
            for attr in ('used_generation', 'timestamps', 'children'):
                getattr(cache, attr, {}).pop(key, None)
    for child in getattr(cache, 'subcaches', {}).values(): _evict(child, names)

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
        try:
            catalog = _catalog()
            observed = {}
            for key, names in catalog.items():
                found = {id(p): p for executor in list(_executors)
                         for p in _cache_patchers(executor.caches.outputs, names)}
                if found:
                    observed[key] = [weakref.ref(p) for p in found.values()]
            with _lock:
                _names.clear()
                _names.update(catalog)
                _observed.clear()
                _observed.update(observed)
        except Exception:
            logging.exception('Model Desk cannot inspect workflow cache')

execution.PromptExecutor.execute = _execute_and_observe
