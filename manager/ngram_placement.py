"""Inspect the Qwen4 embedding table without loading model weights."""
import json
import struct
from pathlib import Path

from model_roots import model_path


# GGUF metadata value types. The variable-length types are string (8)
# and array (9). Tensor types have a separate numbering scheme.
VALUE_BYTES = {0: 1, 1: 1, 2: 2, 3: 2, 4: 4, 5: 4, 6: 4, 7: 1, 10: 8, 11: 8, 12: 8}
TABLE_NAME = b'per_layer_token_embd.weight'
GPU_FALLBACK_WARNING = (
    '当前 llama.cpp 会在 CPU 上查询此 N-gram 表。表仍会加载到显存，'
    '并额外占用约一张表大小的共享 GPU 内存。'
)


def table_layout(path):
    with path.open('rb') as file:
        # Keep reads and seeks inside the header inspection budget even if the
        # model contains corrupt metadata counts or string lengths.
        limit = min(path.stat().st_size, 128 * 1024**2)

        def skip(size):
            if file.tell() + size > limit:
                raise ValueError('GGUF header exceeds inspection limit')
            file.seek(size, 1)

        def unpack(fmt):
            size = struct.calcsize(fmt)
            if file.tell() + size > limit:
                raise ValueError('Incomplete GGUF header')
            return struct.unpack(fmt, file.read(size))

        magic, version, tensor_count, field_count = unpack('<4sIQQ')
        if magic != b'GGUF' or version not in (2, 3) or max(tensor_count, field_count) > 100_000:
            raise ValueError('Unsupported GGUF header')
        for _ in range(field_count):
            skip(unpack('<Q')[0])
            kind, = unpack('<I')
            count = 1
            if kind == 9:
                kind, count = unpack('<IQ')
            if kind == 8:
                for _ in range(count):
                    skip(unpack('<Q')[0])
            else:
                skip(VALUE_BYTES[kind] * count)
        for _ in range(tensor_count):
            name_size, = unpack('<Q')
            if name_size == len(TABLE_NAME):
                name, = unpack(f'<{name_size}s')
            else:
                skip(name_size)
                name = b''
            dimensions, = unpack('<I')
            if not 1 <= dimensions <= 4:
                raise ValueError('Invalid GGUF tensor dimensions')
            *shape, tensor_type, _ = unpack('<' + 'Q' * dimensions + 'IQ')
            if name == TABLE_NAME:
                return tensor_type, shape[0]
    return None


def gpu_placement_warning(root, model):
    if model.get('format') != 'GGUF' or model.get('missing'):
        return None
    try:
        config = json.loads((root / 'configs/llamacpp-worker.json').read_text(encoding='utf-8-sig'))
        if config['version'] != 'b12973':
            return None
    except (OSError, ValueError, KeyError, TypeError):
        return None

    # Check the later shards first, where published Qwen4 GGUFs store the table.
    paths = [item['path'] for item in model.get('files', [])] or [model['path']]
    for name in reversed(paths):
        if Path(name).suffix.lower() != '.gguf':
            continue
        try:
            layout = table_layout(model_path(root, name, shared_only=True))
        except (OSError, ValueError, KeyError, struct.error):
            continue
        if layout is not None:
            tensor_type, row_width = layout
            # b12973 CUDA GET_ROWS requires QK_K alignment for IQ4_NL and MXFP4.
            return GPU_FALLBACK_WARNING if tensor_type in (20, 39) and row_width % 256 else None
    return None
