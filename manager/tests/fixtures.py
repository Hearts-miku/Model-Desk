"""Small, fresh fixtures shared by regression tests; no real models or services."""
from pathlib import Path
import time

from gpu_memory import GIB


def uma_sample():
    """Return independent mutable telemetry for a UMA device on each call."""
    return {'ts': time.time(), 'system_memory': {'total_bytes':64*GIB, 'available_bytes':48*GIB, 'commit_available_bytes':140*GIB},
            'gpus':[{'is_uma':True, 'total_bytes':62.5*GIB, 'free_bytes':60*GIB,
                     'dedicated_used_bytes':2.5*GIB, 'shared_total_bytes':60*GIB,
                     'shared_used_bytes':4*GIB, 'driver_budget_bytes':122*GIB}]}


def write_qwen_suite(root, *, turbo=False, body=b'weight'):
    """Create a Qwen suite, reusing encoder/VAE paths for the Turbo variant."""
    names = (
        ('diffusion_models', 'qwen_image_2.1' + ('_turbo' if turbo else '') + '_bf16'),
        ('text_encoders', 'qwen3vl_8b_bf16'),
        ('vae', 'qwen_image_2.1_vae_bf16'),
    )
    for folder, name in names:
        path = Path(root) / 'shared/image' / folder / (name + '.safetensors')
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(body)
