"""Workspace-owned launch tuning, read afresh for each launch/preview."""
import json
from pathlib import Path

DEFAULTS = {'cache_ram_mib': 0, 'cache_ram_explicit': True,
            'cache_idle_slots': False, 'n_batch': 512, 'n_ubatch': 128}

def llama_defaults(root=None):
    values = dict(DEFAULTS)
    if root is None:
        return values
    path = Path(root) / 'configs' / 'engine-defaults.json'
    try:
        data = json.loads(path.read_text(encoding='utf-8-sig'))
    except FileNotFoundError:
        return values
    except (OSError, ValueError) as exc:
        raise ValueError(f'无法读取引擎配置 {path}: {exc}') from exc
    if not isinstance(data, dict) or set(data) != {'version', 'llama.cpp'} or type(data['version']) is not int or data['version'] != 1:
        raise ValueError('engine-defaults.json 须包含 version: 1 和 llama.cpp 对象')
    settings = data['llama.cpp']
    if not isinstance(settings, dict) or set(settings) - set(DEFAULTS):
        raise ValueError('llama.cpp 引擎配置包含未知参数')
    values.update(settings)
    for key in ('cache_ram_explicit', 'cache_idle_slots'):
        if type(values[key]) is not bool:
            raise ValueError(key + ' 必须为布尔值')
    for key, maximum in (('cache_ram_mib', 8192), ('n_batch', 4096), ('n_ubatch', 512)):
        if type(values[key]) is not int or not (0 if key == 'cache_ram_mib' else 1) <= values[key] <= maximum:
            raise ValueError(key + ' 超出已支持范围')
    if values['n_ubatch'] > values['n_batch']:
        raise ValueError('n_ubatch 不能大于 n_batch')
    return values


def llama_launch_defaults(root, params):
    """Per-model batch settings override workspace defaults; validate the merged pair."""
    values = llama_defaults(root)
    for key in ('n_batch', 'n_ubatch'):
        if key in params:
            values[key] = params[key]
    if values['n_ubatch'] > values['n_batch']:
        raise ValueError('n_ubatch 不能大于 n_batch；留空字段使用工作台默认，请同时检查两个值')
    return values
