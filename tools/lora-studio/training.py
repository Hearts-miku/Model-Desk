import os
import subprocess
import json
import math
from pathlib import Path
from typing import Dict, Any, List
import sys

def resolve_python_executable(python_path: str = None) -> str:
    """Resolve the python executable to use.
    Precedence:
    1. Explicit non‑blank argument.
    2. LORA_STUDIO_PYTHON environment variable.
    3. Workspace‑relative embedded interpreter at tools/lora-studio/env/Scripts/python.exe.
    """
    if python_path and str(python_path).strip():
        return str(python_path)
    env_override = os.getenv('LORA_STUDIO_PYTHON')
    if env_override and env_override.strip():
        return env_override
    workspace_root = Path(os.getenv('LORA_STUDIO_WORKSPACE', str(Path(__file__).resolve().parents[2])))
    return str(workspace_root / 'tools' / 'lora-studio' / 'env' / 'Scripts' / 'python.exe')


# ---------- Configuration Validation ----------

def _ensure_finite(value, name: str):
    # Reject bools explicitly
    if isinstance(value, bool):
        raise ValueError(f"{name} must be a number, not bool")
    if isinstance(value, (int, float)):
        if not math.isfinite(value):
            raise ValueError(f"{name} must be a finite number")
    else:
        # try to convert to float for checks like "NaN"
        try:
            fv = float(value)
            if not math.isfinite(fv):
                raise ValueError(f"{name} must be a finite number")
        except Exception:
            raise ValueError(f"{name} must be a number")


def validate_config(cfg: Dict[str, Any]) -> Dict[str, Any]:
    """Validate configuration parameters for LoRA training.
    Returns a normalized config dict (with proper types) or raises ValueError.
    """
    from acceleration import validate_selection
    validate_selection(cfg)
    # Required fields must be present and be strings (paths)
    required = ['model_path', 'train_file']
    for key in required:
        if key not in cfg:
            raise ValueError(f"{key} is required")
        if isinstance(cfg[key], bool) or not isinstance(cfg[key], str):
            raise ValueError(f"{key} must be a string path")

    # Numeric parameters validation
    # Integer-like fields (must be int > 0) except epochs which may be float >0
    int_fields = ['lora_r', 'lora_alpha', 'batch_size', 'gradient_accumulation', 'max_length']
    for key in int_fields:
        if key in cfg:
            # Reject bool before finite check
            if isinstance(cfg[key], bool):
                raise ValueError(f"{key} must be an integer")
            _ensure_finite(cfg[key], key)
            if not isinstance(cfg[key], int):
                raise ValueError(f"{key} must be an integer")
            iv = int(cfg[key])
            if iv <= 0:
                raise ValueError(f"{key} must be >0")
            cfg[key] = iv
    # epochs may be int or float >0
    if 'epochs' in cfg:
        _ensure_finite(cfg['epochs'], 'epochs')
        if isinstance(cfg['epochs'], bool) or not isinstance(cfg['epochs'], (int, float)):
            raise ValueError('epochs must be a number')
        ev = float(cfg['epochs'])
        if ev <= 0:
            raise ValueError('epochs must be >0')
        cfg['epochs'] = ev

    # Float parameters (learning_rate)
    if 'learning_rate' in cfg:
        _ensure_finite(cfg['learning_rate'], 'learning_rate')
        try:
            fv = float(cfg['learning_rate'])
        except Exception:
            raise ValueError('learning_rate must be a number')
        if fv <= 0:
            raise ValueError('learning_rate must be >0')
        cfg['learning_rate'] = fv

    # dropout special range
    if 'lora_dropout' in cfg:
        _ensure_finite(cfg['lora_dropout'], 'lora_dropout')
        try:
            d = float(cfg['lora_dropout'])
        except Exception:
            raise ValueError('lora_dropout must be a number')
        if not (0.0 <= d <= 1.0):
            raise ValueError('lora_dropout must be between 0 and 1')
        cfg['lora_dropout'] = d

    # precision enum
    if 'precision' in cfg:
        if cfg['precision'] not in ('fp16', 'bf16', 'fp32'):
            raise ValueError('precision must be fp16, bf16, or fp32')

    # target_modules optional – accept comma‑separated string or list
    if 'target_modules' in cfg:
        tm = cfg['target_modules']
        if isinstance(tm, str):
            tm_list = [s.strip() for s in tm.split(',') if s.strip()]
        elif isinstance(tm, (list, tuple)):
            tm_list = list(tm)
        else:
            raise ValueError('target_modules must be a string or list of strings')
        if not tm_list:
            raise ValueError('target_modules cannot be empty')
        for item in tm_list:
            if not isinstance(item, str) or not item:
                raise ValueError('each target module must be a non‑empty string')
        cfg['target_modules'] = 'all-linear' if tm_list == ['all-linear'] else tm_list

    # output_dir must be a string path
    if 'output_dir' in cfg:
        if not isinstance(cfg['output_dir'], str) or isinstance(cfg['output_dir'], bool):
            raise ValueError('output_dir must be a string path')

    # checkpoint / save_steps optional positive integers
    for opt in ['checkpoint_steps', 'save_steps']:
        if opt in cfg:
            _ensure_finite(cfg[opt], opt)
            iv = int(cfg[opt])
            if iv <= 0:
                raise ValueError(f"{opt} must be >0")
            cfg[opt] = iv
    return cfg

# ---------- Dataset Validation ----------

def validate_dataset(file_path: Path) -> Dict[str, Any]:
    """Validate a JSONL training file.
    Returns a dict with keys: valid (bool), errors (list of line numbers), stats (dict).
    """
    errors: List[int] = []
    total = 0
    if not file_path.is_file():
        raise ValueError('File not found')
    with file_path.open('r', encoding='utf-8') as f:
        for i, line in enumerate(f, start=1):
            line = line.strip()
            if not line:
                continue
            total += 1
            try:
                obj = json.loads(line)
                if not isinstance(obj, dict):
                    errors.append(i)
                    continue
                # format 1: output required, must be non‑empty string
                if 'output' in obj:
                    out = obj.get('output')
                    if not isinstance(out, str) or not out.strip():
                        errors.append(i)
                        continue
                    # optional instruction/input must be non‑empty if present
                    for opt in ('instruction', 'input'):
                        if opt in obj:
                            val = obj[opt]
                            if not isinstance(val, str) or not val.strip():
                                errors.append(i)
                                break
                    else:
                        continue
                # format 2: messages list
                if 'messages' in obj and isinstance(obj['messages'], list):
                    has_assistant = False
                    for msg in obj['messages']:
                        if not isinstance(msg, dict) or 'role' not in msg or 'content' not in msg:
                            errors.append(i)
                            break
                        if msg['role'] not in ('system', 'user', 'assistant'):
                            errors.append(i)
                            break
                        if not isinstance(msg['content'], str) or not msg['content']:
                            errors.append(i)
                            break
                        if msg['role'] == 'assistant' and msg['content']:
                            has_assistant = True
                    else:
                        if not has_assistant:
                            errors.append(i)
                        else:
                            continue
                else:
                    errors.append(i)
            except json.JSONDecodeError:
                errors.append(i)
    if total == 0:
        raise ValueError('Empty file')
    return {'valid': len(errors) == 0, 'errors': errors, 'total': total}

# ---------- Model Inspection ----------

def _workspace_path(value: str, roots, label: str) -> Path:
    candidate = Path(value).expanduser().absolute()
    for ancestor in [candidate, *candidate.parents]:
        if ancestor.is_symlink() or (hasattr(ancestor, 'is_junction') and ancestor.is_junction()):
            raise ValueError(f'{label} contains a symlink or junction')
    resolved = candidate.resolve()
    workspace = Path(os.getenv('LORA_STUDIO_WORKSPACE', str(Path(__file__).resolve().parents[2]))).resolve()
    if not any(resolved.is_relative_to(workspace / root) for root in roots):
        raise ValueError(f'{label} must be under ' + ' or '.join(roots))
    return resolved


def validate_output_path(value: str) -> Path:
    if not isinstance(value, str) or not value.strip():
        raise ValueError('output_dir must be specified')
    output = _workspace_path(value, ('shared/loras', 'tools/lora-studio/output-models'), 'output_dir')
    if output.exists():
        raise ValueError('output_dir already exists')
    workspace = Path(os.getenv('LORA_STUDIO_WORKSPACE', str(Path(__file__).resolve().parents[2]))).resolve()
    if output in (workspace / 'shared/loras', workspace / 'tools/lora-studio/output-models'):
        raise ValueError('output_dir must be a new child directory')
    return output


def model_input_root(value=None) -> Path:
    if value is not None and (not isinstance(value, str) or not value.strip()):
        raise ValueError('model_input_dir must be a non-empty directory path')
    workspace = Path(os.getenv('LORA_STUDIO_WORKSPACE', str(Path(__file__).resolve().parents[2])))
    value = value or str(workspace / 'tools/lora-studio/input-models')
    root = _workspace_path(value, ('shared', 'tools/lora-studio/input-models'), 'model_input_dir')
    if not root.is_dir():
        raise ValueError('model_input_dir does not exist or is not a directory')
    return root


def scan_models(value=None) -> List[Dict[str, Any]]:
    """Scan only the selected root, without traversing links or model internals."""
    root = model_input_root(value)
    models = []
    def walk_error(error):
        raise ValueError(f'Cannot scan model directory: {error}') from error
    for current, dirs, files in os.walk(root, followlinks=False, onerror=walk_error):
        folder = Path(current)
        dirs[:] = sorted(d for d in dirs if not d.startswith('.') and
                         not (folder / d).is_symlink() and
                         not (hasattr(Path, 'is_junction') and (folder / d).is_junction()))
        if 'config.json' not in files and not any(f.lower().endswith('.gguf') for f in files):
            continue
        dirs[:] = []
        relative = folder.relative_to(root)
        item = dict(name=str(relative) if relative.parts else folder.name,
                    path=str(folder), supported=False, reason='')
        try:
            inspect_model(str(folder))
            item['supported'] = True
        except Exception as error:
            item['reason'] = str(error)
        models.append(item)
    return sorted(models, key=lambda item: item['name'].casefold())


def inspect_selected_model(config: Dict[str, Any]) -> Dict[str, Any]:
    root = model_input_root(config.get('model_input_dir'))
    selected = _workspace_path(config['model_path'], ('shared', 'tools/lora-studio/input-models'), 'model_path')
    if not selected.is_relative_to(root):
        raise ValueError('model_path is outside selected model_input_dir')
    # Re-scan at preview/start/worker time: stale saved paths cannot bypass selection.
    if not any(Path(item['path']) == selected for item in scan_models(str(root))):
        raise ValueError('model_path was not found in selected model directory; scan again')
    return inspect_model(str(selected))


def inspect_model(model_path: str) -> Dict[str, Any]:
    """Inspect a HuggingFace model directory for a causal LM.
    Checks workspace location using Path.relative_to, rejects symlinks/junctions,
    disallows GGUF files, quantization_config, and non‑causal architectures.
    Validates presence of tokenizer files and safetensors shards.
    Returns a dict with basic info.
    """
    p = _workspace_path(model_path, ('shared', 'tools/lora-studio/input-models'), 'model_path')
    if not p.is_dir():
        raise ValueError('model_path must be a directory')
    # Reject GGUF files anywhere in the directory
    for gguf_file in p.rglob('*.gguf'):
        raise ValueError('GGUF models are not supported')
    # Load config.json
    cfg_path = p / 'config.json'
    if not cfg_path.is_file():
        raise ValueError('Missing config.json in model directory')
    try:
        cfg = json.loads(cfg_path.read_text(encoding='utf-8'))
    except Exception as e:
        raise ValueError(f'Invalid config.json: {e}')
    # Reject quantization_config if present
    if cfg.get('quantization_config'):
        raise ValueError('Quantized models are not supported')
    # Determine if architecture is causal LM via architectures list
    archs = cfg.get('architectures') or []
    qwen_text = cfg.get('model_type') == 'qwen3_5' and 'Qwen3_5ForConditionalGeneration' in archs
    if qwen_text:
        text_cfg = cfg.get('text_config')
        if not isinstance(text_cfg, dict) or text_cfg.get('model_type') != 'qwen3_5_text':
            raise ValueError('Qwen3.5 requires a valid qwen3_5_text text_config')
        if text_cfg.get('quantization_config'):
            raise ValueError('Quantized models are not supported')
    causal = any(isinstance(a, str) and a.lower().endswith('forcausallm') for a in archs)
    if not causal and not qwen_text:
        # fallback to model_type check, but ensure not encoder‑decoder
        if cfg.get('is_encoder_decoder'):
            raise ValueError('Encoder‑decoder models are not supported')
        mt = cfg.get('model_type', '').lower()
        if 'causal' not in mt:
            raise ValueError('Only causal LM models are supported')
    # Verify tokenizer files exist (any of these)
    tokenizer_files = ['tokenizer.json', 'tokenizer.model', 'tokenizer_config.json']
    if not any((p / tf).is_file() for tf in tokenizer_files):
        raise ValueError('Tokenizer files missing in model directory')
    # Verify at least one .safetensors file and that listed shards exist
    safetensors = list(p.rglob('*.safetensors'))
    if not safetensors:
        raise ValueError('No .safetensors files found in model directory')
    # If an index file exists, ensure listed shards are present
    index_file = next((f for f in p.iterdir() if f.name.endswith('.safetensors.index.json')), None)
    if index_file:
        try:
            idx = json.loads(index_file.read_text(encoding='utf-8'))
            for shard in idx.get('weight_map', {}).values():
                if not (p / shard).is_file():
                    raise ValueError(f'Shard file missing: {shard}')
        except Exception as e:
            raise ValueError(f'Invalid safetensors index: {e}')
    info = {'model_path': str(p), 'type': 'causal_lm'}
    if qwen_text or (cfg.get('model_type') == 'qwen3_5_text' and causal):
        info.update(loader='qwen3_5_text', training_scope='text_only', default_target_modules='all-linear')
    return info

# ---------- Environment Inspection ----------

def inspect_environment(python_exe: str = None) -> Dict[str, Any]:
    """Inspect availability of required Python packages using a specified Python executable.
    Returns a dict with:
        'ready': bool – True if all required packages are importable.
        'packages': dict of package name -> version (or None if missing).
        'missing': list of missing package names.
        'error': optional error message if the python executable cannot be run.
    Does not import heavy libraries in the current process.
    """
    # Determine python executable to use
    python_exe = resolve_python_executable(python_exe)
    if not Path(python_exe).is_file():
        return {'ready': False, 'packages': {}, 'missing': [], 'error': f'Python executable not found: {python_exe}'}
    # Script to query package versions
    script = (
        "import json, importlib.util, importlib.metadata, sys;\n"
        "packages = ['torch', 'transformers', 'peft', 'accelerate'];\n"
        "info = {}; missing = [];\n"
        "for p in packages:\n"
        "    try:\n"
        "        spec = importlib.util.find_spec(p);\n"
        "        if spec is None:\n"
        "            raise ImportError;\n"
        "        version = importlib.metadata.version(p);\n"
        "        info[p] = version;\n"
        "    except Exception:\n"
        "        info[p] = None; missing.append(p);\n"
        "result = {'ready': len(missing) == 0, 'packages': info, 'missing': missing};\n"
        "print(json.dumps(result))"
    )
    try:
        completed = subprocess.run([python_exe, '-c', script], capture_output=True, text=True, timeout=30)
        if completed.returncode != 0:
            return {'ready': False, 'packages': {}, 'missing': [], 'error': completed.stderr.strip()}
        result = json.loads(completed.stdout.strip())
        return result
    except Exception as e:
        return {'ready': False, 'packages': {}, 'missing': [], 'error': str(e)}
