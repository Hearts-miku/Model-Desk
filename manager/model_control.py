"""Backend-neutral model controls and ComfyUI's queue-based preload graph."""
from pathlib import Path
import time
import uuid
import adapters


def comfy_prompt(model, stop=False):
    mid = model['id']
    if stop:
        return {'desk_stop': {'class_type': 'ModelDeskUnload', 'inputs': {'suite_id': mid}}}
    if model.get('name') == 'LTX-2.5 Distilled':
        files = {c['role']: Path(c['path']).name for c in model['components']}
        return {
            'model': {'class_type': 'UNETLoader', 'inputs': {'unet_name': files['视频生成主模型'], 'weight_dtype': 'default'}},
            'clip': {'class_type': 'CLIPLoader', 'inputs': {'clip_name': files['文本编码器'], 'type': 'ltxv', 'device': 'default'}},
            'vae': {'class_type': 'VAELoader', 'inputs': {'vae_name': files['视频 VAE']}},
            'audio': {'class_type': 'VAELoader', 'inputs': {'vae_name': files['音频 VAE']}},
            'upscale': {'class_type': 'LatentUpscaleModelLoader', 'inputs': {'model_name': files['空间超分模型']}},
            'start': {'class_type': 'ModelDeskPreload', 'inputs': {'suite_id': mid, 'model': ['model', 0], 'clip': ['clip', 0], 'vae': ['vae', 0], 'audio_vae': ['audio', 0], 'upscale_model': ['upscale', 0]}},
        }
    if model.get('name') not in {'Qwen-Image-2.1', 'Qwen-Image-2.1-Turbo'}:
        raise ValueError('尚未配置此套件的 ComfyUI 启动配方')
    files = {Path(c['path']).parent.name: Path(c['path']).name for c in model['components']}
    return {
        'desk_model': {'class_type': 'UNETLoader', 'inputs': {'unet_name': files['diffusion_models'], 'weight_dtype': 'default'}},
        'desk_clip': {'class_type': 'CLIPLoader', 'inputs': {'clip_name': files['text_encoders'], 'type': 'qwen_image', 'device': 'default'}},
        'desk_vae': {'class_type': 'VAELoader', 'inputs': {'vae_name': files['vae']}},
        'desk_start': {'class_type': 'ModelDeskPreload', 'inputs': {'suite_id': mid, 'model': ['desk_model', 0], 'clip': ['desk_clip', 0], 'vae': ['desk_vae', 0]}},
    }


def run_comfy(endpoint, model, stop_event, root, stopping=False, progress=lambda message:None):
    progress('正在检查 ComfyUI 控制节点与任务队列')
    before = adapters.probe('comfyui', endpoint)
    if not before.get('model_control'):
        raise ValueError('ComfyUI 尚未启用模型控制节点，请在空闲时重启 ComfyUI 后端')
    if before.get('running') or before.get('pending'):
        raise ValueError('ComfyUI 有运行或排队任务，请完成后再启停模型')
    registered = any(m['id'] == model['id'] and (not stopping or (m.get('gpu_bytes') or 0) > 0) for m in before.get('managed_models', []))
    if registered == (not stopping):
        progress('后端模型列表已符合请求状态')
        return {'already_in_state': True}
    # Validate the exact paths resolved by ComfyUI, not only matching basenames.
    if not stopping:
        progress('控制节点可用且队列空闲，正在核对组件路径与工作流节点')
        resolved = adapters.request(endpoint, '/modeldesk/files')
        for component in model['components']:
            path = Path(component['path'])
            actual = resolved.get(path.parent.name, {}).get(path.name)
            if not actual or Path(actual).resolve() != (root/path).resolve():
                raise ValueError('ComfyUI 组件路径与工作台不一致：'+path.name)
        info = adapters.request(endpoint, '/object_info')
        for node in comfy_prompt(model).values():
            if node['class_type'] not in info:
                raise ValueError('缺少 ComfyUI 节点：'+node['class_type'])
        progress('组件路径与工作流节点校验通过')
    prompt_id = str(uuid.uuid4())
    response = adapters.request(endpoint, '/prompt', 'POST',
        {'prompt': comfy_prompt(model, stopping), 'prompt_id': prompt_id, 'client_id': 'model-desk'}, timeout=30)
    if response.get('node_errors') or not response.get('prompt_id'):
        raise RuntimeError('ComfyUI 拒绝模型控制任务：'+str(response))
    prompt_id = response['prompt_id']
    progress('控制任务已提交，正在等待工作流执行结果')
    deadline = time.monotonic() + 1200
    timeouts = 0
    while time.monotonic() < deadline:
        try:
            history = adapters.request(endpoint, '/history/'+prompt_id, timeout=30).get(prompt_id)
            timeouts = 0
        except TimeoutError as exc:
            timeouts += 1
            if timeouts >= 3:
                raise RuntimeError('后端状态读取持续超时；任务可能仍在执行，请核对后端结果') from exc
            if stop_event.wait(1):
                raise RuntimeError('管理器退出；请核对后端任务结果')
            continue
        if history:
            status = history.get('status', {})
            if status.get('status_str') == 'error':
                raise RuntimeError('ComfyUI 模型操作失败：'+str(status.get('messages', []))[-1400:])
            if status.get('completed'):
                progress('工作流已完成，正在核对模型状态')
                live = adapters.request(endpoint, '/modeldesk/models', timeout=30)
                active = any(m['id'] == model['id'] for m in live['models'])
                if active != (not stopping):
                    raise RuntimeError('任务已结束，但后端模型状态与请求不一致')
                progress('后端模型状态核对通过')
                return {'prompt_id': prompt_id, 'verified': True, 'started': active}
        if stop_event.wait(1):
            raise RuntimeError('管理器退出；ComfyUI 任务可能仍在执行，请核对后端状态')
    raise RuntimeError('ComfyUI 模型操作超时；请检查任务记录，勿重复提交')


def runtime_status(model, backends, profiles, jobs):
    kind = model.get('backend', 'xinference')
    if kind == 'qwen_tts_gui':
        return dict(backend=kind, state='external', label='独立语音界面', can_start=False, can_stop=False,
                    error='缺少：'+'、'.join(model['missing_files']) if model.get('missing_files') else '')
    profile = profiles.get(model['id'])
    if (profile or {}).get('parameters', {}).get('model_engine') == 'vLLM':
        kind = 'vllm'
    backend = backends.get(kind, {})
    live = backend.get('managed_models' if kind == 'comfyui' else 'models', [])
    uid = model['id'] if kind == 'comfyui' else (profile or {}).get('uid')
    loaded = next((m for m in live if m.get('id') == uid), None)
    owned_vllm = kind == 'vllm' and backend.get('service',{}).get('managed') and backend.get('service',{}).get('uid') == uid
    active = next((j for j in jobs if j['payload'].get('model_id') == model['id'] and
                   j['kind'] in {'model_start', 'model_stop', 'load'} and j['state'] in {'queued', 'running', 'waiting'}), None)
    known = backend.get('online', False)
    state = 'running' if known and loaded else 'stopped' if known else 'offline'
    label = '已启动' if state == 'running' else '未启动' if known else '后端未连接'
    if owned_vllm and not known:
        state, label = 'unresponsive', 'API 未就绪 · 可停止清理'
    if kind == 'vllm':
        label += ' · vLLM'
    elif (profile or {}).get('parameters', {}).get('model_engine') == 'llama.cpp':
        label += ' · llama.cpp'
    comfy = kind == 'comfyui'
    gpu = (loaded or {}).get('gpu_bytes') or 0
    release = bool(comfy and known and backend.get('model_control') and gpu > 0)
    if comfy and known:
        state, label = 'stopped', '按需加载'
        if release:
            state = 'running'
            label = f'GPU {gpu/1024**3:.2f} GiB' if gpu >= 1024**3 else f'GPU {max(1, round(gpu/1024**2))} MiB'
        elif not backend.get('model_control'):
            state, label = 'unavailable', '需重启 ComfyUI 启用模型控制'
    if active:
        state = 'stopping' if active['kind'] == 'model_stop' else 'starting'
        label = ('停止中' if state == 'stopping' else '启动中') if active['state'] == 'running' else '等待资源' if active['state'] == 'waiting' else '已排队'
        if comfy and state == 'stopping':
            label = '释放中'
    latest = next((j for j in jobs if j['payload'].get('model_id') == model['id'] and j['kind'] in {'model_start', 'model_stop', 'load'}), None)
    error = latest['message'] if latest and latest['state'] == 'failed' else ''
    if comfy and (not release or not latest or latest['kind'] != 'model_stop'):
        error = ''
    if error and not active and not loaded:
        label = '操作失败 · 可重试'
    return {'backend': kind, 'state': state, 'label': label, 'error': error,
            'needs_profile': kind == 'xinference' and not profile,
            'show_release': release,
            'can_start': not comfy and not active and not loaded and not owned_vllm and not model['missing'] and model['complete'] and state != 'unavailable',
            'can_stop': (release and not active and not backend.get('running') and not backend.get('pending')) if comfy else bool((known and loaded or owned_vllm) and not active)}
