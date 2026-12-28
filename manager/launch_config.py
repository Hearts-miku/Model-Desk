"""Local launch policy audited on Windows ARM64 / Xinference 4.1.0.

Re-audit installed engines and adapter call paths before expanding this policy.
Current Qwen models use transformers/multimodal/qwen2_vl.py: its loader ignores
torch_dtype, and its direct-chat path does not use max_num_seqs batching.
"""
import json
import re


def field(key, label, kind='string', group='基本规格', engines=None, **extra):
    return dict(key=key, label=label, kind=kind, group=group, engines=engines or [], **extra)


QWEN_MODELS = ['qwen3.6', 'qwen3.8']
QWEN4_MODEL = 'qwen4-35b-a3b'
QWEN4_MAX_CONTEXT = 1048576
LLAMA_QUANTS = ['Q4_K_M', 'UD-Q4_K_M', 'Q8_0', 'MXFP4']
FIXED_PARAMETERS = {'enable_virtual_env': False, 'enable_flash_attn': False}
FIELDS = [
    field('model_name', '模型名称', required=True, hint='填写与权重匹配的注册名，如 qwen3.8。'),
    field('model_engine', '推理引擎', required=True, choices=['vLLM', 'Transformers', 'llama.cpp'], hint='GGUF 使用 llama.cpp；Safetensors 使用 vLLM 或 Transformers。'),
    field('model_format', '权重格式', choices=['pytorch', 'ggufv2'], hint='GGUF 选择 ggufv2。'),
    field('model_size_in_billions', '参数规模（B）', 'size', hint='须匹配权重和注册规格，无法缩小模型。'),
    field('quantization', '量化规格', choices=['none', *LLAMA_QUANTS], hint='按权重精度选择，不转换权重。'),
    field('n_gpu', 'GPU 分配', 'gpu', '资源与调度', choices=['auto', '1', 'null'], hint='auto 自动，1 用 GPU，null 仅 CPU。GPU 与系统共享内存，容量不可相加。'),
    field('gpu_idx', '指定 GPU 编号', 'json', '资源与调度', choices=['0'], hint='本机仅有 GPU 0。通常留空，纯 CPU 必须留空。'),
    field('replica', '模型副本数', 'int', '资源与调度', minimum=1, hint='每个副本独占内存。大模型建议用默认值 1。'),
    field('request_limits', '并发请求上限', 'int', '资源与调度', minimum=1, hint='llama.cpp 仅 Qwen4 UD-Q4_K_M 可选 1 或 2 槽，其余固定 1 槽。每槽独享所填上下文。vLLM 对应 max_num_seqs，Transformers 限制请求数。'),
    field('context_length', '每次请求上下文长度', 'int', '通用运行参数', minimum=1, hint='输入和输出共用 token 上限。Qwen4-35B-A3B 最高 1048576，受可用内存限制。'),
    field('enable_thinking', '启用思考模式', 'bool', '通用运行参数', models=QWEN_MODELS, hint='两款 Qwen 均支持混合思考。单次请求可覆盖默认值。'),
    field('device', '计算设备', group='引擎参数', engines=['Transformers'], choices=['auto', 'cuda', 'cpu'], hint='建议 auto。cpu 须设 GPU 分配为 null，cuda 须分配 GPU。'),
    field('reasoning_content', '分离思考内容', 'bool', '引擎参数', models=QWEN_MODELS),
    field('kv_cache_gib', 'vLLM KV 缓存（GiB）', 'int', '引擎参数', engines=['vLLM'], minimum=1, hint='短上下文默认 1 GiB。FP8 131072 配置用 8 GiB。'),
    field('n_gpu_layers', 'GPU 层数', 'int', '引擎参数', engines=['llama.cpp'], minimum=0, hint='0 为 CPU；较小值可与其他模型共存。'),
    field('n_threads', 'CPU 推理线程', 'int', '引擎参数', engines=['llama.cpp'], minimum=1),
    field('n_batch', 'Batch 批次 token 上限', 'int', '引擎参数', engines=['llama.cpp'], minimum=1, maximum=4096, hint='1–4096，逻辑批次 token 上限，影响长输入速度。留空用工作台默认值。'),
    field('n_ubatch', 'Ubatch 物理批次 token 上限', 'int', '引擎参数', engines=['llama.cpp'], minimum=1, maximum=512, hint='1–512，不能超过 Batch。值越大可能越耗内存。留空用工作台默认值。'),
    field('ngram_enabled', 'N-gram 推测解码', 'bool', '引擎参数', engines=['llama.cpp'], default=True, hint='默认开启，下次加载生效。匹配长度 12，草稿长度 48，至少命中 1 次。'),
    field('ngram_table_placement', 'N-gram 嵌入表加载位置', 'string', '引擎参数', engines=['llama.cpp'], models=[QWEN4_MODEL], default='auto', choices=['auto', 'cpu', 'gpu'], choice_labels={'auto': '自动', 'cpu': 'CPU 内存', 'gpu': 'GPU 显存'}, hint='自动沿用 llama.cpp 默认机制；CPU 或 GPU 显式加载完整嵌入表，下次启动生效。'),
    field('kv_cache_type', 'KV 缓存精度', 'string', '引擎参数', engines=['llama.cpp'], choices=['f16','q8_0'], hint='K/V 同时量化；Q8 含块缩放开销，循环状态保持原精度。'),
]
SCHEMA = {'version': 10, 'xinference_version': '4.1.0', 'fields': FIELDS,
          'fixed_parameters': FIXED_PARAMETERS,
          'note': '按本机 Windows ARM64、单张 CUDA GPU 和已安装引擎筛选。vLLM 使用 WSL2、原生磁盘缓存和文本模式；当前 FP8 已验证 131072 总上下文，使用 8 GiB KV 缓存；并发上限 2，长输入预填充可能排队。大于 WSL 内存的模型继续使用 Transformers。切换前先停止模型；保存后下次启动生效。',
          'docs_url': 'https://inference.readthedocs.io/en/stable/user_guide/launch.html'}


def normalize_ngram_placement(params):
    """Migrate the former CPU checkbox to an explicit placement choice."""
    if 'ngram_table_cpu' not in params:
        return params
    legacy = params['ngram_table_cpu']
    if type(legacy) is not bool:
        raise ValueError('ngram_table_cpu 必须是布尔值')
    placement = 'cpu' if legacy else 'gpu'
    if params.get('ngram_table_placement', placement) != placement:
        raise ValueError('N-gram 嵌入表加载位置参数冲突')
    normalized = dict(params, ngram_table_placement=placement)
    del normalized['ngram_table_cpu']
    return normalized


def validate_parameters(params):
    params = normalize_ngram_placement(params)
    try:
        json.dumps(params, allow_nan=False)
    except (TypeError, ValueError):
        raise ValueError('启动参数必须是有效 JSON，数值不能是 NaN 或 Infinity') from None
    if params.get('model_type') != 'LLM':
        return
    unknown = set(params) - {f['key'] for f in FIELDS} - {'model_type'} - set(FIXED_PARAMETERS)
    if unknown:
        raise ValueError('当前本机配置不支持以下启动参数：' + ', '.join(sorted(unknown)))
    for key, value in FIXED_PARAMETERS.items():
        if key in params and params[key] is not value:
            raise ValueError(f'{key} 在当前环境中固定为 false')
    for f in FIELDS:
        key, kind = f['key'], f['kind']
        if f.get('required') and not str(params.get(key) or '').strip():
            raise ValueError('请填写 ' + key)
        if key not in params:
            continue
        value = params[key]
        if f.get('models') and params.get('model_name') not in f['models']:
            raise ValueError(f'{key} 尚未核对该模型的支持情况')
        if value is None:
            if key in {'n_gpu', 'gpu_idx'}:
                continue
            raise ValueError(f'{key} 不能为 null；请留空以使用默认值')
        valid = True
        if kind == 'string': valid = isinstance(value, str) and bool(value.strip())
        elif kind == 'bool': valid = isinstance(value, bool)
        elif kind == 'int': valid = type(value) is int and f.get('minimum', 0) <= value <= f.get('maximum', float('inf'))
        elif kind == 'gpu': valid = value == 'auto' or type(value) is int and value == 1
        elif kind == 'size':
            valid = type(value) in {int, float, str} and bool(re.fullmatch(r'\d+(?:[._]\d+)?', str(value))) and float(str(value).replace('_', '.')) > 0
        elif kind == 'json': valid = type(value) is int and value == 0 or isinstance(value, list) and len(value) == 1 and type(value[0]) is int and value[0] == 0
        if kind == 'string' and f.get('choices'): valid = valid and value in f['choices']
        if not valid: raise ValueError(f'{key} 的类型或取值在当前设备上不受支持')
    if params.get('model_engine') == 'vLLM':
        if params.get('n_gpu', 'auto') is None or params.get('device') == 'cpu' or params.get('replica', 1) != 1:
            raise ValueError('vLLM 当前只支持单 GPU、单副本')
        if not 1 <= params.get('kv_cache_gib', 1) <= 8:
            raise ValueError('vLLM KV 缓存须在 1–8 GiB 之间')
        if params.get('request_limits', 2) > 8:
            raise ValueError('vLLM 当前并发上限为 8')
    elif 'kv_cache_gib' in params:
        raise ValueError('kv_cache_gib 仅适用于 vLLM')
    if params.get('model_engine') == 'llama.cpp':
        if params.get('model_format') != 'ggufv2' or params.get('quantization') not in LLAMA_QUANTS:
            raise ValueError('llama.cpp 当前支持 ggufv2 / ' + '、'.join(LLAMA_QUANTS))
        if params.get('replica', 1) != 1:
            raise ValueError('llama.cpp 当前仅支持单副本')
        qwen4_ud = params.get('model_name') == QWEN4_MODEL and params.get('quantization') == 'UD-Q4_K_M'
        max_concurrency = 2 if qwen4_ud else 1
        if params.get('request_limits', 1) > max_concurrency:
            raise ValueError(f'该 llama.cpp 模型的并发上限为 {max_concurrency}')
        if params.get('n_gpu_layers', 48) > 65 or params.get('n_threads', 8) > 20:
            raise ValueError('GPU 层数上限 65，CPU 线程上限 20')
        if 'n_batch' in params and 'n_ubatch' in params and params['n_ubatch'] > params['n_batch']:
            raise ValueError('n_ubatch 不能大于 n_batch')
    elif params.get('model_format') == 'ggufv2' or any(k in params for k in ('n_gpu_layers','n_threads','kv_cache_type','n_batch','n_ubatch','ngram_enabled','ngram_table_placement')):
        raise ValueError('GGUF 与 llama.cpp 引擎参数仅适用于 llama.cpp')
    if params.get('gpu_idx') is not None:
        if 'n_gpu' in params and params['n_gpu'] is None:
            raise ValueError('仅 CPU 模式不能同时指定 gpu_idx')
        if params.get('replica', 1) != 1:
            raise ValueError('多个副本请留空 gpu_idx，由后端调度')
    if params.get('device') == 'cuda' and params.get('n_gpu', 'auto') is None:
        raise ValueError('cuda 设备需要分配 GPU')
    if params.get('device') == 'cpu' and params.get('n_gpu', 'auto') is not None:
        raise ValueError('cpu 设备请将 n_gpu 设为 null')
    if params.get('model_name') in QWEN_MODELS and params.get('context_length', 0) > 262144:
        raise ValueError('context_length 超过该模型注册的 262144 token 上限')
    if params.get('model_name') == QWEN4_MODEL and params.get('context_length', 0) > QWEN4_MAX_CONTEXT:
        raise ValueError(f'context_length 超过 Qwen4-35B-A3B 的 {QWEN4_MAX_CONTEXT} token 原生上限')
