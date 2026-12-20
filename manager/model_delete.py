"""Two-step deletion of local assets; shared dependencies are retained."""
from pathlib import Path
import os
import socket
from urllib.parse import urlsplit

from core import inside, scan
from model_suites import COMPONENT_DIRS


def safe_path(root, relative):
    path = root / relative
    shared = root / 'shared'
    if not inside(path, shared) or path.resolve() == shared.resolve():
        raise ValueError('只允许删除 shared 内的模型文件')
    # Check lexical parents too: resolving first would hide junctions.
    for part in [path, *path.parents]:
        if part == root:
            break
        if part.is_symlink() or part.is_junction():
            raise ValueError('删除路径包含符号链接或目录联接')
    return path


def deletion_plan(root, model):
    models, warnings = scan(root, shared_only=True)
    if warnings:
        raise ValueError('扫描存在错误，无法安全确定文件归属，请先检查模型库')
    others = [m for m in models if m['id'] != model['id']]
    owned = {str(safe_path(root, f['path']).resolve()).casefold()
             for m in others for f in m['files']}
    path = safe_path(root, model['path'])
    files, directories, retained = [], [], []
    # Only a dedicated model directory can include tokenizer/config/support files.
    dedicated = (path.is_dir() and len(path.relative_to(root/'shared').parts) >= 2
                 and path.name not in COMPONENT_DIRS
                 and model.get('backend') != 'comfyui')
    if dedicated and any(inside(root / m['path'], path) or
                         any(inside(root / f['path'], path) for f in m['files']) for m in others):
        dedicated = False
    candidates = [root/f['path'] for f in model['files']]
    if dedicated:
        candidates = []
        for base, dirs, names in os.walk(path, followlinks=False):
            for child in [Path(base), *(Path(base)/d for d in dirs), *(Path(base)/n for n in names)]:
                safe_path(root, child.relative_to(root))
            directories.append(str(Path(base).relative_to(root)))
            candidates.extend(Path(base)/n for n in names)
    for file in sorted(set(candidates)):
        safe_path(root, file.relative_to(root))
        if str(file.resolve()).casefold() in owned:
            retained.append(str(file.relative_to(root)))
            continue
        if not file.exists():
            continue
        if not file.is_file():
            raise ValueError('待删除文件类型已变化，请重新扫描')
        stat = file.stat()
        files.append(dict(path=str(file.relative_to(root)), bytes=stat.st_size,
                          mtime_ns=stat.st_mtime_ns))
    return dict(model_id=model['id'], name=model['name'], path=str(path), files=files,
                directories=sorted(directories), retained=sorted(retained),
                bytes=sum(f['bytes'] for f in files))


def assert_stopped(app, model):
    if model.get('backend') == 'qwen_tts_gui':
        # This external UI has no reliable per-model unload/status API.
        raise ValueError('独立语音界面暂不支持安全删除，请关闭界面后手动管理文件')
    uid = app.config['profiles'].get(model['id'], {}).get('uid')
    names = ('comfyui',) if model.get('backend') == 'comfyui' else ('xinference', 'vllm')
    for name in names:
        cfg = app.config['backends'][name]
        live = app.check_backend(name, {**cfg, 'enabled': True})
        if not live.get('online'):
            endpoint = urlsplit(cfg['endpoint'])
            if live.get('service', {}).get('managed'):
                raise ValueError('后端状态无法确认，请先停止后端再删除')
            try:
                # Windows loopback refusal can arrive just after 2 seconds.
                # Match the adapter timeout; a real timeout still fails closed.
                with socket.create_connection((endpoint.hostname, endpoint.port or 80), timeout=5):
                    pass
            except ConnectionRefusedError:
                continue
            except OSError as exc:
                raise ValueError('无法确认后端已停止，暂不删除') from exc
            raise ValueError('后端端口在线但状态不可读，暂不删除')
        loaded = live.get('managed_models' if name == 'comfyui' else 'models', [])
        if any(m.get('id') in {model['id'], uid} - {None} for m in loaded):
            raise ValueError('模型正在运行，请先停止模型再删除')
        if name != 'comfyui':
            known_uids = {p.get('uid') for p in app.config['profiles'].values()}
            if any(m.get('id') not in known_uids for m in loaded):
                raise ValueError('后端有未关联本地索引的模型，无法确认文件占用，请先停止该模型')
        if name == 'comfyui' and (live.get('running') or live.get('pending') or loaded):
            raise ValueError('ComfyUI 有任务或已加载组件，请先停止相关模型并完成任务')
        if name == 'comfyui' and not live.get('model_control'):
            raise ValueError('无法核对 ComfyUI 组件状态，请先停止后端再删除')


def remove_files(root, plan):
    # No recursive delete: remove only the exact previewed, revalidated files.
    for rec in plan['files']:
        path = safe_path(root, rec['path'])
        stat = path.stat()
        if (stat.st_size, stat.st_mtime_ns) != (rec['bytes'], rec['mtime_ns']):
            raise ValueError('文件已变化，请重新确认删除')
        path.unlink()
    for relative in sorted(plan['directories'], key=lambda p: len(Path(p).parts), reverse=True):
        safe_path(root, relative).rmdir()
