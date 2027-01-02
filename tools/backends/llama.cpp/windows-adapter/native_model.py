"""Xinference llama.cpp adapter backed by the official Windows ARM64 server."""
import ctypes
from ctypes import wintypes as W
import json
import math
import os
from pathlib import Path
import re
import runpy
import secrets
import socket
import subprocess
import threading
import time
import urllib.request

ROOT = Path(__file__).resolve().parents[4]
model_path_checked = runpy.run_path(str(ROOT/'manager/model_roots.py'))['model_path']
normalize_ngram_placement = runpy.run_path(str(ROOT/'manager/launch_config.py'))['normalize_ngram_placement']
WORKER_CONFIG = ROOT / 'configs/llamacpp-worker.json'
EXE = globals().get("DIRECT_EXE") or ROOT / json.loads(WORKER_CONFIG.read_text(encoding='utf-8-sig'))['server_executable']
GIB = 1024**3


class MemoryStatus(ctypes.Structure):
    _fields_ = [('length', W.DWORD), ('load', W.DWORD)] + [
        (name, ctypes.c_uint64) for name in ('total_physical', 'available_physical',
            'total_commit', 'available_commit', 'total_virtual', 'available_virtual', 'extended')
    ]


def check_loading_memory(physical_gib=8, commit_gib=16):
    status = MemoryStatus(length=ctypes.sizeof(MemoryStatus))
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
        raise RuntimeError('llama.cpp 无法读取 Windows 内存余量')
    physical = status.available_physical / GIB
    commit = status.available_commit / GIB
    if physical < physical_gib or commit < commit_gib:
        raise RuntimeError(f'llama.cpp 内存保护：可用物理内存 {physical:.2f} GiB（需要 {physical_gib:g} GiB），'
                           f'提交余量 {commit:.2f} GiB（需要 {commit_gib:g} GiB）')


def speculative_args(uid, enabled=None):
    if enabled is not None and type(enabled) is not bool:
        raise ValueError('ngram_enabled must be boolean')
    if enabled is False:return ['--spec-type','none']
    path=ROOT/'configs/llamacpp-speculative.json'
    data=json.loads(path.read_text(encoding='utf-8-sig')) if path.exists() else {'version':1,'models':{}}
    if data.get('version')!=1 or not isinstance(data.get('models'),dict):
        raise ValueError('Invalid llama.cpp speculative configuration')
    config=data['models'].get(uid)
    if enabled is True:config=dict(config or {},type='ngram-simple')
    if config is None:return []
    kind=config.get('type','none')
    if kind=='none':return ['--spec-type','none']
    if kind!='ngram-simple':raise ValueError('Unsupported speculative type')
    args=['--spec-type','ngram-simple']
    for key,default,maximum in [('size_n',12,1024),('size_m',48,256),('min_hits',1,1024)]:
        value=config.get(key,default)
        if type(value) is not int or not 1<=value<=maximum:
            raise ValueError('Invalid ngram parameter: '+key)
        args.extend(['--spec-ngram-simple-'+key.replace('_','-'),str(value)])
    return args

class Job:
    """Closing the actor's handle kills its owned server, including on crash."""
    def __init__(self):
        class Basic(ctypes.Structure):
            _fields_=[('p',ctypes.c_int64),('j',ctypes.c_int64),('flags',W.DWORD),
                ('min',ctypes.c_size_t),('max',ctypes.c_size_t),('active',W.DWORD),
                ('affinity',ctypes.c_size_t),('priority',W.DWORD),('scheduling',W.DWORD)]
        class Info(ctypes.Structure):
            _fields_=[('basic',Basic),('io',ctypes.c_uint64*6),('pm',ctypes.c_size_t),
                ('jm',ctypes.c_size_t),('peakp',ctypes.c_size_t),('peakj',ctypes.c_size_t)]
        self.k=ctypes.WinDLL('kernel32',use_last_error=True)
        self.k.CreateJobObjectW.argtypes=[ctypes.c_void_p,W.LPCWSTR]
        self.k.CreateJobObjectW.restype=W.HANDLE
        self.k.SetInformationJobObject.argtypes=[W.HANDLE,ctypes.c_int,ctypes.c_void_p,W.DWORD]
        self.k.AssignProcessToJobObject.argtypes=[W.HANDLE,W.HANDLE]
        self.k.CloseHandle.argtypes=[W.HANDLE]
        self.handle=self.k.CreateJobObjectW(None,None)
        if not self.handle: raise ctypes.WinError(ctypes.get_last_error())
        info=Info();info.basic.flags=0x2000
        if not self.k.SetInformationJobObject(self.handle,9,ctypes.byref(info),ctypes.sizeof(info)):
            self.close();raise ctypes.WinError(ctypes.get_last_error())
    def assign(self,proc):
        if not self.k.AssignProcessToJobObject(self.handle,int(proc._handle)):
            raise ctypes.WinError(ctypes.get_last_error())
    def close(self):
        if self.handle:
            self.k.CloseHandle(self.handle);self.handle=None

def stop(self):
    lock=getattr(self,'_native_lock',None)
    if lock is None:return
    with lock:
        proc=getattr(self,'_native_proc',None)
        job=getattr(self,'_native_job',None)
        if job:job.close()
        if proc:
            if proc.poll() is None:proc.terminate()
            proc.wait(timeout=30)
        log=getattr(self,'_native_log',None)
        if log:log.close()
        record=getattr(self,'_native_record',None)
        if record:record.unlink(missing_ok=True)
        keyfile=getattr(self,'_native_keyfile',None)
        if keyfile:keyfile.unlink(missing_ok=True)
        self._native_proc=None

def projector_args(model_path, abilities, configured):
    model_dir = model_path.parent
    if configured:
        try:
            projector = model_path_checked(ROOT, model_dir / configured, shared_only=True)
        except ValueError as exc:
            raise ValueError('Configured multimodal_projector must be a local shared file or in a configured model directory') from exc
        if not projector.is_file():
            raise ValueError('Configured multimodal_projector must be a local shared file: ' + str(projector))
        return ['--mmproj', str(projector)]
    if 'vision' not in abilities:
        return []

    # Local GGUF packs keep the projector beside the weights or in components/.
    projectors = set()
    for directory in (model_dir, model_dir / 'components'):
        if not directory.is_dir() or not directory.resolve().is_relative_to(model_dir):
            continue
        for candidate in directory.iterdir():
            if re.fullmatch(r'mmproj(?:[-_.].*)?\.gguf', candidate.name, re.IGNORECASE):
                projector = candidate.resolve()
                if projector.is_relative_to(model_dir) and projector.is_file():
                    projectors.add(projector)

    if len(projectors) > 1:
        names = ', '.join(str(path.relative_to(model_dir)) for path in sorted(projectors))
        raise ValueError('Multiple local multimodal projectors; set multimodal_projector explicitly: ' + names)
    return ['--mmproj', str(projectors.pop())] if projectors else []


def load(self):
    self._native_lock=threading.RLock()
    path = model_path_checked(ROOT, self.model_path, shared_only=True)
    if path.suffix.lower()!='.gguf' or not path.is_file():
        raise ValueError('Native llama.cpp requires a local GGUF')
    cfg=self._llamacpp_model_config
    vision_args = projector_args(path, self.model_family.model_ability or [], cfg.get('multimodal_projector'))
    ctx=int(cfg.get('n_ctx',131072))
    parallel = cfg.get('n_parallel', 1)
    is_qwen4 = getattr(self.model_family, 'model_name', None) == 'qwen4-35b-a3b'
    max_parallel = 2 if is_qwen4 and getattr(self, 'quantization', None) == 'UD-Q4_K_M' else 1
    if type(parallel) is not int or not 1 <= parallel <= max_parallel:
        raise ValueError(f'Unsupported llama.cpp parallel slot count; maximum is {max_parallel}')
    max_ctx = 262144 if self.model_uid == 'qwen3.6-35b-a3b-q8-0' else 131072
    if is_qwen4:
        max_ctx = min(self.model_family.context_length or 1048576, 1048576)
    if ctx % parallel or not 1 <= ctx // parallel <= max_ctx:
        raise ValueError('Unsupported context size per llama.cpp slot')
    loading_memory = cfg.get('modeldesk_loading_memory', {})
    physical_gib = loading_memory.get('physical_gib', 8)
    commit_gib = loading_memory.get('commit_gib', 16)
    if not all(type(value) in (int, float) and math.isfinite(value) and value >= minimum
               for value, minimum in ((physical_gib, 8), (commit_gib, 16))):
        raise ValueError('Invalid llama.cpp loading memory thresholds')
    with socket.socket() as sock:
        sock.bind(('127.0.0.1',getattr(self,'direct_port',0)));port=sock.getsockname()[1]
    self._native_url=f'http://127.0.0.1:{port}'
    self._native_key=secrets.token_hex(32)
    if hasattr(self, 'direct_port'):
        key = ROOT/'configs/private/native-server.key'
        try:
            with key.open('x', encoding='ascii') as f:
                f.write(self._native_key)
        except FileExistsError:
            self._native_key = key.read_text(encoding='ascii').strip()
            if not re.fullmatch('[a-f0-9]{64}', self._native_key):
                raise ValueError('Invalid native server key')
    folder=ROOT/'data/llamacpp-native';folder.mkdir(parents=True,exist_ok=True)
    self._native_keyfile=ROOT/'configs/private'/f'llama-native-{os.getpid()}.key'
    self._native_record=folder/f'model-{os.getpid()}.json'
    self._native_thinking=bool(cfg.get('enable_thinking',False))
    args=[str(EXE),'--model',str(path),'--host','127.0.0.1','--port',str(port),
        '--alias',self.model_uid,'--ctx-size',str(ctx),'--parallel',str(parallel),
        '--n-gpu-layers',str(cfg.get('n_gpu_layers',65)),'--threads',str(cfg.get('n_threads',8)),
        '--batch-size',str(cfg.get('n_batch',512)),'--ubatch-size',str(cfg.get('n_ubatch',128)),
        '--cache-type-k','q8_0' if cfg.get('cache_type_k')==8 else 'f16',
        '--cache-type-v','q8_0' if cfg.get('cache_type_v')==8 else 'f16',
        '--flash-attn','on','--jinja','--cache-ram','0','--no-cache-idle-slots','--api-key-file',str(self._native_keyfile),
        '--chat-template-kwargs',json.dumps({'enable_thinking':self._native_thinking})]
    # Fixed workspace policy: disable mmap, including for older manager payloads.
    args.extend(['--load-mode', 'none'])
    if parallel > 1:
        args.append('--no-kv-unified')
    if is_qwen4:
        placement = normalize_ngram_placement(cfg).get('ngram_table_placement', 'auto')
        if placement not in ('auto', 'cpu', 'gpu'):
            raise ValueError('Unsupported N-gram table placement')
        if placement != 'auto':
            buffer = 'CPU' if placement == 'cpu' else 'CUDA0'
            args.extend(['--lazy-mode', 'off', '--override-tensor', f'per_layer_token_embd={buffer}'])
    args.extend(vision_args)
    args.extend(speculative_args(self.model_uid, cfg.get('ngram_enabled')))
    try:
        check_loading_memory(physical_gib, commit_gib)
        self._native_keyfile.write_text(self._native_key,encoding='ascii')
        self._native_log=(folder/f'server-{os.getpid()}.log').open('wb',buffering=0)
        self._native_log.write(f'\nNative Windows launch {time.strftime("%Y-%m-%d %H:%M:%S")} [{self.model_uid}]\n'.encode())
        self._native_job=Job()
        self._native_proc=subprocess.Popen(args,cwd=EXE.parent,stdin=subprocess.DEVNULL,
            stdout=self._native_log,stderr=self._native_log,creationflags=0x08000000)
        self._native_job.assign(self._native_proc)
        self._native_record.write_text(json.dumps({'pid':self._native_proc.pid,'actor_pid':os.getpid(),
            'uid':self.model_uid,'context':ctx,'endpoint':self._native_url,'started':time.time(),'isolated_log':True}))
        deadline=time.monotonic()+600
        while time.monotonic()<deadline:
            if self._native_proc.poll() is not None:
                raise RuntimeError(f'Native llama-server exited {self._native_proc.returncode}; see {self._native_log.name}')
            check_loading_memory()
            try:
                ready = request(self, '/health', timeout=.5).get('status') == 'ok'
            except (OSError,ValueError):pass
            else:
                if ready:
                    check_loading_memory()
                    return
            time.sleep(.5)
        raise TimeoutError('Native llama-server loading exceeded 600 seconds')
    except BaseException:
        stop(self);raise

def request(self,path,data=None,*,timeout=None):
    headers={'Authorization':'Bearer '+self._native_key,'Content-Type':'application/json'}
    req=urllib.request.Request(self._native_url+path,
        data=json.dumps(data).encode() if data is not None else None,headers=headers)
    opener=urllib.request.build_opener(urllib.request.ProxyHandler({}))
    response=opener.open(req,timeout=timeout if timeout is not None else (600 if data else 2))
    if data and data.get('stream'):
        def chunks():
            with response:
                for line in response:
                    if line.startswith(b'data: '):
                        payload=line[6:].strip()
                        if payload==b'[DONE]':break
                        if payload:yield json.loads(payload)
        return chunks()
    with response:return json.load(response)

def completion(self,path,field,value,config):
    data=dict(config or {})
    # Xinference passes tool definitions as an iterator. Materialize only this
    # known collection before forwarding the JSON request to llama-server.
    if data.get('tools') is not None:
        data['tools'] = list(data['tools'])
    for name in ('stopping_criteria','logits_processor','request_id'):
        data.pop(name,None)
    data.update({field:value,'model':self.model_uid})
    kwargs=dict(data.get('chat_template_kwargs') or {})
    default_thinking = self._native_thinking
    if field == 'messages' and self.model_uid == 'qwen4-35b-a3b-ud-q4-k-m':
        effort = kwargs.get('reasoning_effort', data.get('reasoning_effort'))
        # The compatibility registry accepts medium, while this Qwen4 template uses high.
        if effort == 'medium':
            effort = 'high'
            kwargs['reasoning_effort'] = effort
            data.pop('reasoning_effort', None)
        if effort in ('low', 'high', 'xhigh'):
            default_thinking = True
    kwargs.setdefault('enable_thinking', default_thinking)
    if field=='messages':data['chat_template_kwargs']=kwargs
    return request(self,path,data)

def chat(self,messages,generate_config=None):
    return completion(self,'/v1/chat/completions','messages',messages,generate_config)

def generate(self,prompt,generate_config=None):
    return completion(self,'/v1/completions','prompt',prompt,generate_config)

def install():
    from xinference.model.llm.llama_cpp.core import XllamaCppModel
    XllamaCppModel.check_lib=classmethod(lambda cls: True if EXE.is_file() else (False,'Native llama-server missing'))
    XllamaCppModel.load=load
    XllamaCppModel.stop=stop
    XllamaCppModel.chat=chat
    XllamaCppModel.generate=generate
    # Importing Xinference builds its engine catalog before this adapter is installed.
    from xinference.model import llm
    from xinference.model.llm.llm_family import LlamaCppLLMSpecV2
    for family in llm.BUILTIN_LLM_FAMILIES:
        if family.model_name == 'gpt-oss':
            if not any(s.model_format == 'ggufv2' and str(s.model_size_in_billions) == '120'
                       and s.quantization == 'MXFP4' for s in family.model_specs):
                family.model_specs.append(LlamaCppLLMSpecV2(
                    model_format='ggufv2', model_size_in_billions=120, quantization='MXFP4',
                    model_id='ggml-org/gpt-oss-120b-GGUF',
                    model_file_name_template='gpt-oss-120b-MXFP4.gguf'))
            llm.generate_engine_config_by_model_family(family)
        if family.model_name in ('qwen3.6', 'qwen3.8'):
            llm.generate_engine_config_by_model_family(family)
    # Persisted custom GGUF registrations were matched before the native
    # check_lib override, unlike registrations submitted after worker startup.
    for family in llm.get_user_defined_llm_families():
        if any(spec.model_format == 'ggufv2' for spec in family.model_specs):
            llm.generate_engine_config_by_model_family(family)
