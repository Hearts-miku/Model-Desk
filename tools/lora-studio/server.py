import os
import sys
from pathlib import Path
sys.path.append(str(Path(__file__).parent))
import json
import threading
import time
import urllib.parse
from http.server import HTTPServer, SimpleHTTPRequestHandler
from pathlib import Path
from typing import Any, Dict, List
from jobs import job_manager
import training
import acceleration
validate_config = training.validate_config
validate_dataset = training.validate_dataset
inspect_model = training.inspect_model
inspect_environment = training.inspect_environment
# Ensure required root directories exist (input and output models)
workspace_root = Path(os.getenv('LORA_STUDIO_WORKSPACE', str(Path(__file__).resolve().parents[2])))
(input_root := workspace_root / 'tools' / 'lora-studio' / 'input-models').mkdir(parents=True, exist_ok=True)
(output_root := workspace_root / 'tools' / 'lora-studio' / 'output-models').mkdir(parents=True, exist_ok=True)
(workspace_root / 'tools' / 'lora-studio' / 'datasets').mkdir(parents=True, exist_ok=True)

WORKSPACE_ROOT = Path(os.getenv('LORA_STUDIO_WORKSPACE', str(Path(__file__).resolve().parents[2])))
DATA_DIR = WORKSPACE_ROOT / 'data' / 'lora-studio'
CONFIG_PATH = DATA_DIR / 'config.json'
SAMPLE_JSONL = DATA_DIR / 'sample.jsonl'

# Ensure data directory exists
DATA_DIR.mkdir(parents=True, exist_ok=True)

def load_config() -> Dict[str, Any]:
    if CONFIG_PATH.is_file():
        try:
            return json.loads(CONFIG_PATH.read_text(encoding='utf-8'))
        except Exception:
            return {}
    return {}

def save_config(cfg: Dict[str, Any]):
    # atomic write
    tmp = CONFIG_PATH.with_suffix('.tmp')
    tmp.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding='utf-8')
    os.replace(tmp, CONFIG_PATH)

def generate_token() -> str:
    import secrets
    return secrets.token_urlsafe(32)

def get_token() -> str:
    cfg = load_config()
    token = cfg.get('token')
    if not token:
        token = generate_token()
        cfg['token'] = token
        save_config(cfg)
    return token

def is_localhost(host: str) -> bool:
    return host.startswith('127.0.0.1') or host.startswith('::1')

def safe_path(p: str) -> Path:
    # Resolve and ensure within workspace root, no symlinks, no traversal
    p_path = Path(p).expanduser().resolve()
    if not str(p_path).startswith(str(WORKSPACE_ROOT)):
        raise ValueError('Path outside workspace')
    # Check each parent for symlink/junction
    for parent in [p_path] + list(p_path.parents):
        if parent.is_symlink():
            raise ValueError('Symlink not allowed')
    return p_path

def validate_jsonl(file_path: Path) -> Dict[str, Any]:
    errors: List[int] = []
    if not file_path.is_file():
        return {'valid': False, 'errors': ['File not found']}
    with file_path.open('r', encoding='utf-8') as f:
        for i, line in enumerate(f, start=1):
            line = line.strip()
            if not line:
                errors.append(i)
                continue
            try:
                obj = json.loads(line)
                if not isinstance(obj, dict):
                    errors.append(i)
                    continue
                # format 1
                if {'input', 'output'}.issubset(obj.keys()):
                    continue
                # format 2
                if 'messages' in obj and isinstance(obj['messages'], list):
                    for msg in obj['messages']:
                        if not isinstance(msg, dict) or 'role' not in msg or 'content' not in msg:
                            errors.append(i)
                            break
                    else:
                        continue
                errors.append(i)
            except json.JSONDecodeError:
                errors.append(i)
    if not errors and file_path.stat().st_size == 0:
        return {'valid': False, 'errors': ['Empty file']}
    return {'valid': len(errors) == 0, 'errors': errors}

def generate_preview_cmd(cfg: Dict[str, Any]) -> str:
    # model_path validation
    model_path = cfg.get('model_path')
    if not model_path:
        raise ValueError('model_path required')


    # numeric validation helpers
    def positive_int(key):
        v = cfg.get(key)
        if v is None:
            return
        try:
            iv = int(v)
        except Exception:
            raise ValueError(f'{key} must be integer')
        if iv <= 0:
            raise ValueError(f'{key} must be >0')
    def positive_float(key):
        v = cfg.get(key)
        if v is None:
            return
        try:
            fv = float(v)
        except Exception:
            raise ValueError(f'{key} must be float')
        if fv <= 0:
            raise ValueError(f'{key} must be >0')
    # specific checks
    positive_int('lora_r')
    positive_int('lora_alpha')
    if 'lora_dropout' in cfg:
        try:
            d = float(cfg['lora_dropout'])
            if not (0.0 <= d <= 1.0):
                raise ValueError('lora_dropout must be between 0 and 1')
        except Exception:
            raise ValueError('lora_dropout must be float')
    positive_float('learning_rate')
    positive_int('epochs')
    positive_int('batch_size')
    positive_int('gradient_accumulation')
    positive_int('max_length')
    if 'precision' in cfg and cfg['precision'] not in ('fp16', 'bf16', 'fp32'):
        raise ValueError('precision must be fp16, bf16, or fp32')
    out_dir = cfg.get('output_dir')
    if out_dir:
        try:
            od = safe_path(out_dir)
        except Exception as e:
            raise ValueError(str(e))
        expected_prefix = str(WORKSPACE_ROOT / 'shared' / 'image' / 'loras')
        if not str(od).startswith(expected_prefix):
            raise ValueError('output_dir must be under shared/image/loras')
        if od.exists():
            raise ValueError('output_dir already exists')
    # build command
    parts = ['python -m peft.trainer']
    mapping = {
        'model_path': '--model_path',
        'train_file': '--train_file',
        'output_dir': '--output_dir',
        'lora_r': '--lora_r',
        'lora_alpha': '--lora_alpha',
        'lora_dropout': '--lora_dropout',
        'target_modules': '--target_modules',
        'learning_rate': '--learning_rate',
        'epochs': '--num_train_epochs',
        'batch_size': '--per_device_train_batch_size',
        'gradient_accumulation': '--gradient_accumulation_steps',
        'max_length': '--max_seq_length',
        'precision': '--',
    }
    for key, flag in mapping.items():
        val = cfg.get(key)
        if val is None:
            continue
        if key == 'precision':
            parts.append(f'--{val}')
        elif key == 'target_modules':
            parts.append(f"{flag} \"{val}\"")
        else:
            parts.append(f"{flag} {val}")
    return ' \
  '.join(parts)

class LoRAHandler(SimpleHTTPRequestHandler):
    static_dir = Path('.')  # will be set by run_server

    def translate_path(self, path):
        # Serve files from the static directory regardless of cwd
        path = urllib.parse.unquote(path.split('?', 1)[0])
        path = path.lstrip('/')
        safe_path = Path(self.static_dir, path).resolve()
        if not str(safe_path).startswith(str(self.static_dir.resolve())):
            return str(self.static_dir / '404.html')
        return str(safe_path)

    def do_GET(self):
        # Verify request originates from allowed host (127.0.0.1 or configured localhost)
        host = self.headers.get('Host')
        expected_host = f'127.0.0.1:{self.server.server_address[1]}'
        if host != expected_host:
            self.send_response(403)
            self.end_headers()
            self.wfile.write(b'Forbidden host')
            return
        # Optional Origin check – if present it must match the server origin
        origin = self.headers.get('Origin')
        expected_origin = f'http://127.0.0.1:{self.server.server_address[1]}'
        if origin and origin != expected_origin:
            self.send_response(403)
            self.end_headers()
            self.wfile.write(b'Forbidden origin')
            return
        if not is_localhost(self.client_address[0]):
            self.send_response(403)
            self.end_headers()
            self.wfile.write(b'Forbidden')
            return
        if self.path == '/health':
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.end_headers()
            self.wfile.write(json.dumps({'status': 'ok','service':'lora-studio','workspace':str(WORKSPACE_ROOT)}).encode('utf-8'))
            return
        if self.path == '/token':
            token = get_token()
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.end_headers()
            self.wfile.write(json.dumps({'token': token}).encode('utf-8'))
            return
        if self.path == '/config':
            cfg = load_config()
            cfg_public = {k: v for k, v in cfg.items() if k != 'token'}
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.end_headers()
            self.wfile.write(json.dumps(cfg_public, ensure_ascii=False, indent=2).encode('utf-8'))
            return
        # serve static files
        # Serve only whitelisted static assets (ignore query string)
        parsed = urllib.parse.urlparse(self.path)
        path_only = parsed.path
        if path_only == '/defaults':
            dataset_root = WORKSPACE_ROOT / 'tools' / 'lora-studio' / 'datasets'
            sample_file = dataset_root / 'ui-verification.jsonl'
            defaults = {
                'data_input_dir': str(dataset_root),
                'default_train_file': str(sample_file) if sample_file.is_file() else '',
                'model_input_dir': str(WORKSPACE_ROOT / 'tools' / 'lora-studio' / 'input-models'),
                'model_output_dir': str(WORKSPACE_ROOT / 'tools' / 'lora-studio' / 'output-models'),
                'default_python_exe': training.resolve_python_executable(None)
            }
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.end_headers()
            self.wfile.write(json.dumps(defaults, ensure_ascii=False).encode('utf-8'))
            return
        if path_only in ('/', '/index.html', '/app.js', '/language.js', '/style.css'):
            if path_only == '/' or path_only == '/index.html':
                file_path = self.static_dir / 'index.html'
            elif path_only in ('/app.js', '/language.js'):
                file_path = self.static_dir / path_only[1:]
            else:  # '/style.css'
                file_path = self.static_dir / 'style.css'
            if file_path.is_file():
                ext = file_path.suffix.lower()
                ctype = 'application/octet-stream'
                if ext == '.html':
                    ctype = 'text/html; charset=utf-8'
                elif ext == '.js':
                    ctype = 'application/javascript; charset=utf-8'
                elif ext == '.css':
                    ctype = 'text/css; charset=utf-8'
                try:
                    data = file_path.read_bytes()
                except Exception:
                    self.send_response(500)
                    self.end_headers()
                    return
                self.send_response(200)
                self.send_header('Content-Type', ctype)
                self.end_headers()
                self.wfile.write(data)
                return


        if path_only == '/models':
            params = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            try:
                models = training.scan_models(params.get('model_input_dir', [None])[0])
            except ValueError as error:
                self.send_response(400)
                self.send_header('Content-Type', 'application/json')
                self.end_headers()
                self.wfile.write(json.dumps({'error': str(error)}).encode('utf-8'))
                return
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.end_headers()
            self.wfile.write(json.dumps(models, ensure_ascii=False).encode('utf-8'))
            return
        if path_only == '/accelerators':
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.end_headers()
            self.wfile.write(json.dumps(list(acceleration.PROFILES.values()), ensure_ascii=False).encode('utf-8'))
            return
        if path_only == '/env':
            query = urllib.parse.urlparse(self.path).query
            params = urllib.parse.parse_qs(query)
            python_exe = params.get('python_exe', [None])[0]
            env_info = inspect_environment(python_exe)
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.end_headers()
            self.wfile.write(json.dumps(env_info, ensure_ascii=False).encode('utf-8'))
            return
        if path_only == '/jobs':
            jobs = job_manager.list_jobs()
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.end_headers()
            self.wfile.write(json.dumps(jobs, ensure_ascii=False).encode('utf-8'))
            return
        if self.path.startswith('/jobs/') and self.path.endswith('/log'):
            job_id = self.path.split('/')[-2]
            try:
                log_content = job_manager.get_log(job_id)
                self.send_response(200)
                self.send_header('Content-Type', 'text/plain; charset=utf-8')
                self.end_headers()
                self.wfile.write(log_content.encode('utf-8'))
            except KeyError:
                self.send_response(404)
                self.end_headers()
            return
        if self.path == '/adapters':
            adapters = []
            # Scan shared adapters
            shared_loras = Path(os.getenv('LORA_STUDIO_WORKSPACE', str(Path(__file__).resolve().parents[2]))) / 'shared' / 'loras'
            if shared_loras.is_dir():
                for d in shared_loras.iterdir():
                    if (d / 'adapter_config.json').is_file() and (d / 'adapter_model.safetensors').is_file():
                        adapters.append(str(d))
            # Scan output-models adapters
            output_loras = Path(os.getenv('LORA_STUDIO_WORKSPACE', str(Path(__file__).resolve().parents[2]))) / 'tools' / 'lora-studio' / 'output-models'
            if output_loras.is_dir():
                for d in output_loras.iterdir():
                    if (d / 'adapter_config.json').is_file() and (d / 'adapter_model.safetensors').is_file():
                        adapters.append(str(d))
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.end_headers()
            self.wfile.write(json.dumps(adapters, ensure_ascii=False).encode('utf-8'))
            return
        self.send_response(404)
        self.end_headers()

    def do_POST(self):
        if not is_localhost(self.client_address[0]):
            self.send_response(403)
            self.end_headers()
            self.wfile.write(b'Forbidden')
            return
        origin = self.headers.get('Origin')
        host = self.headers.get('Host')
        expected_origin = f'http://127.0.0.1:{self.server.server_address[1]}'
        # Enforce Origin only if it is present
        if origin and origin != expected_origin:
            self.send_response(403)
            self.end_headers()
            self.wfile.write(b'Forbidden origin')
            return
        if host != f'127.0.0.1:{self.server.server_address[1]}':
            self.send_response(403)
            self.end_headers()
            self.wfile.write(b'Forbidden host')
            return
        token = get_token()
        auth = self.headers.get('Authorization', '')
        if not auth.startswith('Bearer '):
            self.send_response(401)
            self.end_headers()
            self.wfile.write(b'Unauthorized')
            return
        if auth.split(' ', 1)[1] != token:
            self.send_response(403)
            self.end_headers()
            self.wfile.write(b'Invalid token')
            return
        length = int(self.headers.get('Content-Length', 0))
        if length > 2 * 1024 * 1024:
            self.send_response(413)
            self.end_headers()
            self.wfile.write(b'Request entity too large')
            return
        body = self.rfile.read(length) if length else b''
        try:
            data = json.loads(body.decode('utf-8')) if body else {}
        except Exception:
            self.send_response(400)
            self.end_headers()
            self.wfile.write(b'Invalid JSON')
            return
        if self.path == '/config':
            try:
                validate_config(data)
            except ValueError as ve:
                self.send_response(400)
                self.end_headers()
                self.wfile.write(str(ve).encode('utf-8'))
                return
            cfg = load_config()
            cfg.update(data)
            cfg['token'] = token
            save_config(cfg)
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.end_headers()
            self.wfile.write(json.dumps({'status': 'saved'}).encode('utf-8'))
            return
        if self.path == '/validate':
            train_file = data.get('train_file')
            if not train_file:
                self.send_response(400)
                self.end_headers()
                self.wfile.write(b'Missing train_file')
                return
            try:
                fp = safe_path(train_file)
            except Exception as e:
                self.send_response(400)
                self.end_headers()
                self.wfile.write(str(e).encode('utf-8'))
                return
            try:
                result = validate_dataset(fp)
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.end_headers()
                self.wfile.write(json.dumps(result, ensure_ascii=False).encode('utf-8'))
            except ValueError as e:
                # Return JSON error structure for validation failures (e.g., empty file)
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.end_headers()
                self.wfile.write(json.dumps({'valid': False, 'errors': [str(e)]}).encode('utf-8'))
            return
        if self.path == '/acceleration/check':
            try:
                cfg = validate_config(data)
                model_info = training.inspect_selected_model(cfg)
                result = acceleration.inspect_acceleration(cfg, model_info)
            except Exception as error:
                result = {'ready': False, 'error': str(error)}
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.end_headers()
            self.wfile.write(json.dumps(result, ensure_ascii=False).encode('utf-8'))
            return
        if self.path == '/preview':
            # Ensure model_path exists
            model_path = data.get('model_path')
            if not model_path:
                self.send_response(400)
                self.end_headers()
                self.wfile.write(b'model_path required')
                return
            try:
                mp = safe_path(model_path)
            except Exception as e:
                self.send_response(400)
                self.end_headers()
                self.wfile.write(str(e).encode('utf-8'))
                return
            # Build preview plan without executing training
            plan = {}
            blockers = []
            # Validate and normalize config
            try:
                cfg = validate_config(data)
            except ValueError as ve:
                blockers.append(str(ve))
                cfg = None
            if cfg:
                # Model inspection
                try:
                    model_info = training.inspect_selected_model(cfg)
                except Exception as e:
                    blockers.append(str(e))
                    model_info = None
                # Dataset validation
                try:
                    dataset_info = validate_dataset(Path(cfg['train_file']).expanduser().resolve())
                    if not dataset_info.get('valid'):
                        blockers.append('Dataset validation failed')
                except Exception as e:
                    blockers.append(str(e))
                    dataset_info = None
                # Output dir checks
                workspace_root = Path(os.getenv('LORA_STUDIO_WORKSPACE', str(Path(__file__).resolve().parents[2])))
                try:
                    training.validate_output_path(cfg.get('output_dir'))
                except ValueError as e:
                    blockers.append(str(e))
                # Environment inspection
                env_info = inspect_environment(cfg.get('python_exe'))
                if not env_info.get('ready', False):
                    # Include missing packages and any error message in blockers
                    missing = env_info.get('missing', [])
                    err_msg = env_info.get('error')
                    parts = []
                    if missing:
                        parts.append('missing: ' + ', '.join(missing))
                    if err_msg:
                        parts.append('error: ' + err_msg)
                    blockers.append('Environment not ready: ' + ('; '.join(parts) if parts else ''))
                operator_info = acceleration.inspect_acceleration(cfg, model_info) if model_info else {
                    'ready': False, 'error': 'Select a supported model before checking acceleration'}
                if not operator_info.get('ready'):
                    blockers.append('Acceleration not ready: ' + operator_info.get('error', 'operator check failed'))
                # Build plan
                plan = {
                    'model': model_info,
                    'dataset': dataset_info,
                    'config': cfg,
                    'environment': env_info,
                    'acceleration': operator_info,
                }
                # Command (snapshot path placeholder)
                command = []
                if not blockers:
                    resolved = training.resolve_python_executable(cfg.get('python_exe'))
                    command = [resolved, '-u', str(Path(__file__).parent / 'train_worker.py'), '--config', '<snapshot_path>']
                response = {'plan': plan, 'ready': not blockers, 'blockers': blockers, 'command': command}
            else:
                response = {'plan': {}, 'ready': False, 'blockers': blockers, 'command': []}
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.end_headers()
            self.wfile.write(json.dumps(response, ensure_ascii=False).encode('utf-8'))
            return
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.end_headers()
            self.wfile.write(json.dumps(response, ensure_ascii=False).encode('utf-8'))
            return
        # POST job actions
        if self.path == '/jobs/start':
            # Require confirm flag
            if not data.get('confirm'):
                self.send_response(400)
                self.end_headers()
                self.wfile.write(b'confirm:true required')
                return
            config = data.get('config')
            if not isinstance(config, dict):
                self.send_response(400)
                self.end_headers()
                self.wfile.write(b'config missing or invalid')
                return
            try:
                job_id, meta = job_manager.start_job(config)
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.end_headers()
                self.wfile.write(json.dumps({'job_id': job_id, 'status': meta['status']}).encode('utf-8'))
            except Exception as e:
                self.send_response(400)
                self.end_headers()
                self.wfile.write(str(e).encode('utf-8'))
            return
        if self.path.startswith('/jobs/') and self.path.endswith('/cancel'):
            job_id = self.path.split('/')[-2]
            try:
                job_manager.cancel_job(job_id)
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.end_headers()
                self.wfile.write(json.dumps({'canceled': True}).encode('utf-8'))
            except Exception as e:
                self.send_response(400)
                self.end_headers()
                self.wfile.write(str(e).encode('utf-8'))
            return
        self.send_response(404)
        self.end_headers()


def run_server(port=8766):
    server_address = ('127.0.0.1', port)
    LoRAHandler.static_dir = Path(__file__).parent / 'static'
    httpd = HTTPServer(server_address, LoRAHandler)
    print(f'LoRA Studio server listening on http://127.0.0.1:{port}')
    httpd.serve_forever()

if __name__ == '__main__':
    port_env = os.getenv('LORA_STUDIO_PORT')
    port = int(port_env) if port_env and port_env.isdigit() else 8766
    try:
        run_server(port=port)
    except Exception as e:
        import traceback, sys
        sys.stderr.write('Server failed to start:\n')
        sys.stderr.write(traceback.format_exc())
        raise
