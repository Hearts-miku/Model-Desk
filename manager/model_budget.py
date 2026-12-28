"""Conservative admission estimates, not measured inference peaks."""
import json
import math
from pathlib import Path

from launch_config import QWEN4_MAX_CONTEXT, QWEN4_MODEL, normalize_ngram_placement
from model_roots import model_path

GIB = 1024**3

# Calibration applies to the dynamically loaded BF16 suite.
# Match component sizes as well as names: other exports retain generic estimates.
LTX_CALIBRATED_COMPONENTS = {
    'ltx-2.5-22b-distilled-transformer-bf16.safetensors': 42018190584,
    'gemma4-12b-with-proj-ltx-2.5-bf16.safetensors': 26263858182,
    'ltx-2.5-video-vae-bf16.safetensors': 1472223346,
    'ltx-2.5-audio-vae-bf16.safetensors': 364866540,
    'ltx-2.5-latent-spatial-upscaler-x2-bf16-1.0.safetensors': 995778752,
}


def calibrated_ltx(model):
    components = model.get('components', [])
    return (model.get('backend') == 'comfyui' and model.get('complete') is True
            and model.get('quantization') == 'BF16'
            and len(components) == len(LTX_CALIBRATED_COMPONENTS)
            and not any(c.get('missing') for c in components)
            and {c.get('name'): c.get('bytes') for c in components} == LTX_CALIBRATED_COMPONENTS
            and model['bytes'] == sum(LTX_CALIBRATED_COMPONENTS.values()))


def estimate_model(root, model, parameters=None, *, roots=None):
    p = normalize_ngram_placement(parameters or {})
    weights = max(0, model['bytes']) / GIB
    replicas = max(1, int(p.get('replica', 1)))
    concurrency = max(1, int(p.get('request_limits') or 1))
    config = {}
    path = None
    if not model.get('missing'):
        path = model_path(root, model['path'], roots=roots)
        if path.is_file():
            path = path.parent
        try:
            if not (path/'config.json').is_symlink():
                config = json.loads((path/'config.json').read_text(encoding='utf-8'))
        except (OSError, ValueError):
            pass
    if not isinstance(config, dict):
        config = {}
    cfg = config.get('text_config', config)
    if not isinstance(cfg, dict):
        cfg = {}
    llm = p.get('model_type') == 'LLM' or model.get('type') in ('llm', 'vision')
    context = int(p.get('context_length') or cfg.get('max_position_embeddings') or 32768) if llm else 0
    warnings = []
    cache = 0
    mode = 'weight_only'
    llama = p.get('model_engine') == 'llama.cpp'
    qwen4 = llama and p.get('model_name') == QWEN4_MODEL
    if qwen4:
        # Ten sparse attention blocks. Each cell has 2x256 K and V channels,
        # plus the 128-channel raw and pooled indexer keys, in the K cache type.
        cell_bytes = 10*(2*2*256 + 2*128)*(34/32 if p.get('kv_cache_type') == 'q8_0' else 2)
        cache = math.ceil(context/256)*256*cell_bytes/GIB + 0.1  # recurrent states
    elif llm:
        try:
            layers = int(cfg['num_hidden_layers'])
            heads = int(cfg.get('num_key_value_heads', cfg.get('num_attention_heads')))
            dim = int(cfg.get('head_dim') or int(cfg['hidden_size'])//int(cfg['num_attention_heads']))
            kinds = cfg.get('layer_types')
            if kinds is not None:
                if len(kinds) != layers or any(k not in ('linear_attention', 'full_attention') for k in kinds):
                    raise ValueError('unknown layer types')
                full = kinds.count('full_attention')
            else:
                full = layers
            dtype = cfg.get('dtype', cfg.get('torch_dtype', 'float32'))
            element = 2 if dtype in ('bfloat16', 'float16') else 4
            if min(layers, heads, dim, context) <= 0:
                raise ValueError('invalid dimensions')
            cache = 2*full*heads*dim*context*element/GIB
            if p.get('model_engine') == 'llama.cpp' and p.get('kv_cache_type') == 'q8_0':
                # Q8_0 packs 32 values and a two-byte block scale. Only the
                # attention KV is quantized; recurrent/conv state stays below.
                cache = 2*full*heads*dim*context*(34/32)/GIB
            linear = layers-full
            if linear:
                # Recurrent states are FP32; convolution state uses model dtype.
                value_heads = int(cfg['linear_num_value_heads'])
                key_dim = int(cfg['linear_key_head_dim'])
                value_dim = int(cfg['linear_value_head_dim'])
                conv_width = 2*int(cfg['linear_num_key_heads'])*key_dim+value_heads*value_dim
                cache += linear*(value_heads*key_dim*value_dim*4+conv_width*int(cfg['linear_conv_kernel_dim'])*element)/GIB
            mode = 'config_kv'
        except (KeyError, TypeError, ValueError, ZeroDivisionError):
            cache = context/32768*4
            mode = 'fallback'
            warnings.append('缺少可识别的缓存结构，按每 32K token 4 GiB 保守估算；需实测校准')
    cache *= concurrency
    if p.get('model_engine') == 'vLLM':
        cache = p.get('kv_cache_gib', 1)
        context = p.get('context_length', 4096)
        mode = 'vllm_fixed_kv'
        warnings.append('vLLM 文本模式，固定 KV 预算；上下文是否能容纳由启动检查确认')
    runtime = max(4, weights*0.10) + cache*2
    gpu = (weights+cache+runtime)*replicas
    host = max(4, weights*0.10)*replicas
    if llama:
        # UMA totals count each weight buffer once.
        layers_with_output = 41 if qwen4 else 65
        fraction = min(1, p.get('n_gpu_layers',48)/layers_with_output)
        table_gib = 0
        placement = p.get('ngram_table_placement', 'auto')
        if qwen4 and model.get('quantization') == 'UD-Q4_K_M':
            # This published split contains only the n-gram embedding tensor.
            table_shard = 'qwen4-35b-a3b-ud-q4_k_m-00002-of-00002.gguf'
            table_bytes = next((f['bytes'] for f in model.get('files', [])
                                if Path(f['path']).name.lower() == table_shard and f['bytes'] == 11520258240), 0)
            table_gib = table_bytes/GIB
        cpu_table = table_gib if placement != 'gpu' else 0
        runtime = 4
        if qwen4:
            runtime += 2*context/QWEN4_MAX_CONTEXT  # context-dependent indexer buffers
            projector = path/'components/mmproj-BF16.gguf' if path else None
            if projector and projector.is_file() and projector.resolve() == projector:
                runtime += projector.stat().st_size/GIB
        gpu = (weights-table_gib)*fraction+(table_gib-cpu_table)+cache+runtime
        from engine_defaults import llama_defaults
        host = cpu_table+(weights-table_gib)*(1-fraction)+2+llama_defaults(root)['cache_ram_mib']/1024
        if table_gib and placement == 'auto':
            warnings.append('自动加载的 N-gram 文件映射页可能驻留系统内存，按完整表预留。')
        elif table_gib and placement == 'gpu':
            # b12973 fit-params reports a full-sized host compute buffer even
            # when the IQ4_NL table itself is allocated on CUDA0.
            host += table_gib
            warnings.append('当前 IQ4_NL N-gram 表显存模式仍可能需要整表大小的主机计算缓冲区。')
        mode = 'llamacpp_qwen4_sparse' if qwen4 else 'llamacpp_partial_offload'
    warnings.append('临时张量与加载副本为经验余量；长上下文、多模态和后端算法仍可能超出估算')
    if not p and calibrated_ltx(model):
        # Standard retention peaked below 70 GiB private commit across repeated
        # runs. This already includes CUDA allocations and loading overhead;
        # do not add a second host copy or GPU reserve to the commit requirement.
        # Never assume the optional staged mode is installed/enabled.
        return {'mode': 'ltx_dynamic_measured', 'weights_gib': round(weights, 3),
                'cache_gib': 0, 'runtime_gib': round(74-weights, 3),
                'host_loading_gib': 0, 'context_length': 0,
                'replicas': 1, 'concurrency': 1,
                'gpu_gib': 74, 'commit_gib': 74,
                # Calibrated envelope includes working buffers and headroom.
                # User reserve replaces this allowance only when larger.
                'gpu_included_headroom_gib': 74-weights,
                'commit_includes_gpu_reserve': True,
                'measured_peak_gib': 70, 'measurement_margin_gib': 4,
                'warnings': ['LTX 动态加载校准：提交为 70 GiB + 4 GiB 余量，另加系统预留；GPU 门槛取 74 GiB 与权重加 GPU 预留的较大值，避免重复预留',
                             '依据 768×512、49 帧、单任务实测；启动预算不保证更大分辨率、帧数或并发推理峰值']}
    # llama.cpp's fixed runtime allowance overlaps the global GPU headroom.
    # Preserve its 4 GiB floor, topping up only when the user reserve is larger.
    headroom = {'gpu_included_headroom_gib': 4} if llama else {}
    return {**headroom, 'mode':mode, 'weights_gib':round(weights*replicas,3),
            'cache_gib':round(cache*replicas,3), 'runtime_gib':round(runtime*replicas,3),
            'host_loading_gib':round(host,3), 'context_length':context,
            'replicas':replicas, 'concurrency':concurrency,
            'gpu_gib':math.ceil(gpu*10)/10, 'commit_gib':math.ceil((gpu+host)*10)/10,
            'warnings':warnings}
