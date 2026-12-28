"""Local model libraries shared by the catalogue and backend launchers."""
import json
import os
from pathlib import Path


class InvalidModelPath(ValueError):
    pass


def configured_roots(workspace):
    try:
        cfg = json.loads((workspace/'configs/manager.json').read_text(encoding='utf-8-sig'))
    except (OSError, ValueError):
        return []
    roots = cfg.get('extra_model_roots', [])
    return roots if isinstance(roots, list) else []


def local_directory(value):
    if not isinstance(value, str) or not value.strip() or any(c in value for c in '\0\r\n'):
        raise ValueError('请输入本机模型目录的绝对路径')
    path = Path(value.strip())
    if not path.is_absolute() or path.drive.startswith('\\\\') or '..' in path.parts:
        raise ValueError('请输入本机模型目录的绝对路径')
    return path


def available(path):
    try:
        # Do not follow a mount redirected since the user saved the directory.
        return (not path.is_symlink() and not path.is_junction() and
                path.resolve(strict=True) == path and path.is_dir() and os.access(path, os.R_OK))
    except (OSError, ValueError):
        return False


def _directories(workspace, values, previous=(), warnings=None):
    roots = []
    for value in values:
        try:
            path = local_directory(value)
            if any(path.is_relative_to(p) or p.is_relative_to(path) for p in [workspace, *roots]):
                raise ValueError('模型根目录不能重复、相互嵌套或与工作空间重叠：' + str(path))
            # Unplugged drives must not block unrelated settings changes.
            if str(path) not in previous and not available(path):
                raise ValueError('目录不存在、不可读或包含链接：' + str(path))
            roots.append(path)
        except ValueError as exc:
            if warnings is None:
                raise
            warnings.append(str(exc))
    return roots


def validate_roots(workspace, values, previous=()):
    if not isinstance(values, list):
        raise ValueError('额外模型根目录必须是路径列表')
    return [str(path) for path in _directories(workspace, values, previous)]


def active_roots(workspace, values=None, warnings=None):
    if values is None:
        values = configured_roots(workspace)
    return _directories(workspace, values, warnings=[] if warnings is None else warnings)


def model_path(workspace, value, *, shared_only=False, roots=None):
    """Recheck the allowlist at use time, including after an external disk swap."""
    workspace = Path(workspace).resolve()
    path = workspace / value
    base = workspace/'shared' if shared_only else workspace
    if not path.is_relative_to(base):
        if roots is None:
            roots = active_roots(workspace)
        if not any(path.is_relative_to(p) for p in roots):
            raise InvalidModelPath('模型路径不在已配置的本地模型目录内')
    if path.resolve() != path or path.is_symlink() or path.is_junction():
        raise InvalidModelPath('模型路径不能包含链接或目录联接')
    return path
