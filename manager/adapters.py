"""Version-sensitive engine integration is isolated here. No model downloading."""
import json
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit, quote
from urllib.request import Request, build_opener, ProxyHandler, HTTPRedirectHandler

class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise ValueError('后端返回重定向；请配置最终本地地址')

def validate_endpoint(value):
    url = urlsplit(value)
    if url.scheme != 'http' or url.hostname not in {'127.0.0.1', 'localhost', '::1'} or url.username or url.password or url.query or url.fragment or url.path not in ('','/'):
        raise ValueError('后端地址必须是本机 HTTP 地址，例如 http://127.0.0.1:9997')
    if not url.port or not 1 <= url.port <= 65535:
        raise ValueError('请填写有效端口')
    return value.rstrip('/')

def request(endpoint, path, method='GET', payload=None, timeout=5, api_key=None):
    endpoint = validate_endpoint(endpoint)
    headers = {'Content-Type':'application/json'}
    if api_key: headers['Authorization'] = 'Bearer ' + api_key
    req = Request(endpoint+path, data=json.dumps(payload).encode() if payload is not None else None, method=method, headers=headers)
    try:
        with build_opener(ProxyHandler({}), NoRedirect()).open(req, timeout=timeout) as res:
            raw = res.read(8*1024*1024)
            return json.loads(raw) if raw else {}
    except HTTPError as exc:
        detail = exc.read(2048).decode('utf-8', errors='replace')
        raise RuntimeError(f'后端 HTTP {exc.code}: {detail}') from exc
    except URLError as exc:
        raise RuntimeError(f'无法连接后端：{exc.reason}') from exc

def management_login(endpoint, credentials):
    # Do not expose server response bodies (which may contain credentials) in jobs.
    try:
        result = request(endpoint, '/token', 'POST', credentials, timeout=15)
        token = result.get('access_token')
        if not isinstance(token, str) or not token.strip():
            raise ValueError('missing access token')
        return token
    except Exception:
        raise RuntimeError('Xinference 管理员登录失败；请检查本机登录配置和后端状态') from None


def probe(kind, endpoint, api_key=None):
    if kind in {'xinference', 'vllm'}:
        result = request(endpoint, '/v1/models', api_key=api_key)
        if not isinstance(result, dict) or not isinstance(result.get('data'), list):
            raise ValueError('Xinference 返回的模型列表格式不兼容')
        return {'models':result['data']}
    if kind == 'comfyui':
        stats = request(endpoint, '/system_stats')
        queue = request(endpoint, '/queue')
        if not isinstance(stats, dict) or 'system' not in stats:
            raise ValueError('ComfyUI 返回的系统信息格式不兼容')
        control = {}
        try:
            control = request(endpoint, '/modeldesk/models')
        except Exception:
            pass  # Older/unextended ComfyUI remains usable for workflow management.
        return {'system':stats, 'running':len(queue.get('queue_running',[])), 'pending':len(queue.get('queue_pending',[])),
                'model_control': control.get('version') == 1, 'managed_models': control.get('models', [])}
    raise ValueError('未知后端')

def launch_payload(profile, model_path, root=None):
    # The caller validates the local asset path. Never accept a remote model path.
    from launch_config import validate_parameters, FIXED_PARAMETERS, QWEN4_MODEL, normalize_ngram_placement
    params = normalize_ngram_placement(dict(profile['parameters']))
    if params.get('model_engine') == 'llama.cpp':
        validate_parameters(params)
        from engine_defaults import llama_launch_defaults
        concurrency = params.get('request_limits', 1)
        return {'model_engine':'llama.cpp','model_uid':profile['uid'],'model_type':'LLM',
                'model_name':params['model_name'],'model_format':'ggufv2',
                'model_size_in_billions':params.get('model_size_in_billions'),
                'quantization':params['quantization'],'model_path':str(model_path),
                'worker_ip':'127.0.0.1:19982','n_gpu':1,'gpu_idx':0,'replica':1,
                'enable_virtual_env':False,'request_limits':concurrency,
                'n_ctx':params.get('context_length',4096)*concurrency,'n_parallel':concurrency,
                'n_gpu_layers':params.get('n_gpu_layers',48),'n_threads':params.get('n_threads',8),
                **llama_launch_defaults(root, params),
                'ngram_enabled':params.get('ngram_enabled',True),
                **({'ngram_table_placement': params.get('ngram_table_placement', 'auto')}
                   if params['model_name'] == QWEN4_MODEL else {}),
                'use_mmap':False,'load_mode':'none','use_mlock':False,
                # Audited xllamacpp 2026.10.11870 enum values: F16=1, Q8_0=8.
                'cache_type_k':8 if params.get('kv_cache_type')=='q8_0' else 1,
                'cache_type_v':8 if params.get('kv_cache_type')=='q8_0' else 1,
                'flash_attn_type':1 if params.get('kv_cache_type')=='q8_0' else -1,
                'enable_thinking':params.get('enable_thinking',False),
                'reasoning_content':params.get('reasoning_content',False)}
    if params.get('model_engine') == 'vLLM':
        validate_parameters(params)
        return {'model_engine':'vLLM','model_uid':profile['uid'],'model_type':'LLM',
                'model_name':params['model_name'],'model_format':params.get('model_format','pytorch'),
                'model_size_in_billions':params.get('model_size_in_billions'),
                'quantization':params.get('quantization','none'),
                'model_path':str(model_path),'worker_ip':'127.0.0.1:19978',
                'n_gpu':1,'gpu_idx':0,'replica':1,'enable_virtual_env':False,
                'max_model_len':params.get('context_length',4096),
                'max_num_seqs':params.get('request_limits',2),'request_limits':params.get('request_limits',2),
                'kv_cache_memory_bytes':params.get('kv_cache_gib',1)*1024**3,
                'gpu_memory_utilization':0.33,'kernel_config':{'moe_backend':'triton'},
                'language_model_only':True,'safetensors_load_strategy':'lazy',
                'enable_thinking':params.get('enable_thinking',False),
                'reasoning_content':params.get('reasoning_content',False)}
    validate_parameters(params)
    if params.get('model_type') == 'LLM':
        params.update(FIXED_PARAMETERS)
    params['model_path'] = str(Path(model_path).resolve())
    params['model_uid'] = profile['uid']
    params['worker_ip'] = '127.0.0.1:19977'
    return params

def launch(endpoint, profile, model_path, api_key=None):
    return request(endpoint, '/v1/models', 'POST', launch_payload(profile, model_path), timeout=600, api_key=api_key)

def unload(endpoint, uid, api_key=None):
    if not uid or len(uid)>160:
        raise ValueError('无效模型 UID')
    return request(endpoint, '/v1/models/'+quote(uid, safe=''), 'DELETE', timeout=120, api_key=api_key)
