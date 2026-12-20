"""Explicit training operator profiles. No models, weights or optimizers are loaded."""
import importlib
import json
import os
from pathlib import Path
import subprocess
import sys

PROFILES = {
    'none': {'id': 'none', 'name': '不启用额外算子（默认）', 'vendor': '通用',
             'description': 'Qwen3.5 使用 PyTorch 参考实现；不启用本工具提供的 FLA 算子。'},
    'qwen_fla': {'id': 'qwen_fla', 'name': 'Qwen3.5 · FLA / Triton', 'vendor': 'Qwen',
                 'description': '适用于 Qwen3.5 文本训练，FP16 / BF16、NVIDIA CUDA。加速 DeltaNet 与门控归一化；卷积保留 PyTorch 实现。',
                 'source': 'Qwen 的 Transformers 实现集成的开源算子，由 fla-org / Triton 社区维护，并非全部由 Qwen 开发。',
                 'sources': ['https://huggingface.co/docs/transformers/en/model_doc/qwen3_5',
                             'https://github.com/fla-org/flash-linear-attention',
                             'https://github.com/triton-lang/triton-windows']},
}
_KERNELS = ('causal_conv1d_fn', 'causal_conv1d_update', 'chunk_gated_delta_rule',
            'fused_recurrent_gated_delta_rule', 'FusedRMSNormGated')


def prepare_runtime(config):
    """Point the embedded interpreter at its own wheel-bundled JIT tools."""
    if config.get('acceleration', 'none') != 'qwen_fla':
        return
    workspace = Path(os.getenv('LORA_STUDIO_WORKSPACE', str(Path(__file__).resolve().parents[2])))
    os.environ.setdefault('TRITON_CACHE_DIR', str(workspace / 'cache/lora-triton'))
    if os.name == 'nt':
        from importlib.metadata import distribution
        root = Path(distribution('triton-windows').locate_file('triton'))
        # sysconfig.platlib points below Scripts for embedded Python, whereas our
        # installed packages live in env/Lib. Do not patch global sysconfig or packages.
        compiler = root / 'runtime/tcc/tcc.exe'
        cuda = root / 'backends/nvidia'
        if compiler.is_file():
            os.environ.setdefault('CC', str(compiler))
        if (cuda / 'bin/ptxas.exe').is_file():
            os.environ.setdefault('CUDA_PATH', str(cuda))


def validate_selection(config, model_info=None):
    mode = config.get('acceleration', 'none')
    if not isinstance(mode, str) or mode not in PROFILES:
        raise ValueError('acceleration must be none or qwen_fla')
    if mode == 'qwen_fla':
        if config.get('precision', 'fp32') not in ('bf16', 'fp16'):
            raise ValueError('Qwen FLA requires bf16 or fp16 precision')
        if model_info is not None and model_info.get('loader') != 'qwen3_5_text':
            raise ValueError('Qwen FLA only supports the Qwen3.5 text architecture')
    return mode


def configure_worker(config, model_info):
    """Apply the selection before model construction, inside this worker only."""
    mode = validate_selection(config, model_info)
    if model_info.get('loader') != 'qwen3_5_text':
        return {'mode': mode, 'convolution': 'model_default'}
    prepare_runtime(config)
    # Load Qwen's reference implementation without importing potentially broken
    # optional packages. Explicit enablement below imports only our chosen kernels.
    utilities = importlib.import_module('transformers.utils.import_utils')
    absent = object()
    availability = ('is_flash_linear_attention_available', 'is_causal_conv1d_available')
    original = {name: getattr(utilities, name, absent) for name in availability}
    try:
        for name in availability:
            setattr(utilities, name, lambda: False)
        module = importlib.import_module('transformers.models.qwen3_5.modeling_qwen3_5')
    finally:
        for name, value in original.items():
            if value is absent:
                delattr(utilities, name)
            else:
                setattr(utilities, name, value)
    # Do not let presence of optional packages silently override the chosen mode.
    for name in _KERNELS:
        setattr(module, name, None)
    module.is_fast_path_available = False
    if mode == 'qwen_fla':
        import torch
        if not torch.cuda.is_available():
            raise RuntimeError('Qwen FLA requires an available CUDA device')
        from fla.modules import FusedRMSNormGated
        from fla.ops.gated_delta_rule import chunk_gated_delta_rule, fused_recurrent_gated_delta_rule
        module.FusedRMSNormGated = FusedRMSNormGated
        module.chunk_gated_delta_rule = chunk_gated_delta_rule
        module.fused_recurrent_gated_delta_rule = fused_recurrent_gated_delta_rule
    return {'mode': mode, 'convolution': 'pytorch', 'full_fast_path': False}


def inspect_acceleration(config, model_info):
    """Run an isolated, bounded operator check; never invoke the training worker."""
    try:
        mode = validate_selection(config, model_info)
        if mode == 'none':
            return {'ready': True, 'mode': mode, 'scope': 'extra_operators_disabled'}
        from training import resolve_python_executable
        command = [resolve_python_executable(config.get('python_exe')), '-X', 'utf8',
                   str(Path(__file__).resolve()), '--probe', config['precision']]
        result = subprocess.run(command, capture_output=True, text=True, encoding='utf-8',
                                errors='replace', timeout=180,
                                creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0)
        lines = [line for line in result.stdout.splitlines() if line.startswith('LORA_OPERATOR_RESULT=')]
        if not lines:
            raise RuntimeError((result.stderr or result.stdout or f'Probe exit {result.returncode}')[-3000:])
        report = json.loads(lines[-1].split('=', 1)[1])
        if result.returncode:
            report['ready'] = False
        return report
    except Exception as error:
        return {'ready': False, 'mode': config.get('acceleration', 'none'), 'error': str(error)}


def probe(precision):
    """Tiny synthetic CUDA operators and derivatives, no model/trainer/optimizer."""
    import importlib.metadata as metadata
    report = {'ready': False, 'mode': 'qwen_fla', 'precision': precision,
              'scope': 'synthetic_operator_forward_backward_only',
              'convolution': 'pytorch', 'full_fast_path': False,
              'warnings': ['卷积使用 PyTorch 实现；这不是完整模型训练或提速测试。']}
    try:
        prepare_runtime({'acceleration': 'qwen_fla'})
        report['packages'] = {name: metadata.version(name) for name in
                              ('torch', 'transformers', 'flash-linear-attention', 'fla-core', 'einops')}
        report['packages']['triton'] = metadata.version('triton-windows' if os.name == 'nt' else 'triton')
        import torch
        if not torch.cuda.is_available():
            raise RuntimeError('CUDA device is unavailable')
        if precision == 'bf16' and not torch.cuda.is_bf16_supported():
            raise RuntimeError('CUDA device does not support bf16')
        report['gpu'] = torch.cuda.get_device_name(0)
        report['compute_capability'] = list(torch.cuda.get_device_capability(0))
        configure_worker({'acceleration': 'qwen_fla', 'precision': precision}, {'loader': 'qwen3_5_text'})
        from transformers.models.qwen3_5 import modeling_qwen3_5 as module
        torch.manual_seed(17)
        dtype = {'bf16': torch.bfloat16, 'fp16': torch.float16}[precision]
        # Test the installed 0.8B's head dimension (128), using only 64 tokens / 2 heads.
        shape = (1, 64, 2, 128)
        q, k, v = [torch.randn(shape, device='cuda', dtype=dtype, requires_grad=True) for _ in range(3)]
        g = (-torch.rand(shape[:3], device='cuda', dtype=torch.float32)).requires_grad_()
        beta = torch.rand(shape[:3], device='cuda', dtype=dtype, requires_grad=True)
        kwargs = dict(g=g, beta=beta, use_qk_l2norm_in_kernel=True, output_final_state=False)
        out, _ = module.chunk_gated_delta_rule(q, k, v, **kwargs)
        reference, _ = module.torch_chunk_gated_delta_rule(q, k, v, **kwargs)
        torch.testing.assert_close(out, reference, atol=0.02, rtol=0.05)
        out.float().square().mean().backward()
        for name, tensor in zip(('q', 'k', 'v', 'g', 'beta'), (q, k, v, g, beta)):
            if tensor.grad is None or not torch.isfinite(tensor.grad).all().item():
                raise RuntimeError(f'DeltaNet gradient check failed: {name}')
        norm = module.FusedRMSNormGated(128, eps=1e-6, activation='silu').to(device='cuda', dtype=dtype)
        x = torch.randn((8, 128), device='cuda', dtype=dtype, requires_grad=True)
        z = torch.randn_like(x, requires_grad=True)
        normalized = norm(x, z)
        norm_reference = (x.float() * torch.rsqrt(x.float().square().mean(-1, keepdim=True) + 1e-6)
                          * norm.weight.float() * torch.nn.functional.silu(z.float())).to(dtype)
        torch.testing.assert_close(normalized, norm_reference, atol=0.03, rtol=0.05)
        normalized.float().square().mean().backward()
        if any(t.grad is None or not torch.isfinite(t.grad).all().item() for t in (x, z, norm.weight)):
            raise RuntimeError('RMSNorm gradient check failed')
        torch.cuda.synchronize()
        report.update(ready=True, checks=['DeltaNet forward vs PyTorch', 'DeltaNet finite gradients',
                                         'RMSNorm forward vs PyTorch', 'RMSNorm finite gradients'],
                      max_output_error=float((out - reference).abs().max().item()))
    except Exception as error:
        report['error'] = f'{type(error).__name__}: {error}'
    return report


if __name__ == '__main__':
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    workspace = Path(__file__).resolve().parents[2]
    os.environ.setdefault('TRITON_CACHE_DIR', str(workspace / 'cache/lora-triton'))
    os.environ['HF_HUB_OFFLINE'] = '1'
    os.environ['TRANSFORMERS_OFFLINE'] = '1'
    if len(sys.argv) != 3 or sys.argv[1] != '--probe' or sys.argv[2] not in ('fp16', 'bf16'):
        raise SystemExit('Usage: acceleration.py --probe fp16|bf16')
    result = probe(sys.argv[2])
    print('LORA_OPERATOR_RESULT=' + json.dumps(result, ensure_ascii=False), flush=True)
    raise SystemExit(0 if result['ready'] else 1)
