"""Windows control plane for the isolated ModelDesk-vLLM WSL2 distribution."""
from pathlib import Path
from contextlib import contextmanager
import hashlib
import json
import logging
import os
import re
import shutil
import subprocess
import tarfile
import threading
import time

import adapters
from core import atomic_json, read_json

DISTRO = 'ModelDesk-vLLM'
ENDPOINT = 'http://127.0.0.1:9997'
WORKER = '127.0.0.1:19978'
GIB = 1024**3

def load_log_step(line):
    shards = re.search(r'Loading safetensors checkpoint shards:.*?\|\s*(\d+)/(\d+)', line)
    if shards:
        return f'权重分片已读取 {shards[1]}/{shards[2]}'
    for marker, label in [('Loading weights took', '权重加载完成'),
                          ('torch.compile took', '模型编译阶段完成'),
                          ('Graph capturing finished', 'CUDA Graph 捕获完成')]:
        if marker in line:
            return label

@contextmanager
def observe_load_log(path, progress):
    # Only consume output appended during this launch. The API and UID probe
    # remain authoritative even if the engine changes its log format.
    try:
        offset = path.stat().st_size if path.exists() else 0
    except OSError:
        offset = None
    done = threading.Event()
    def follow():
        if offset is None:
            return
        position = offset
        pending = b''
        try:
            while True:
                finished = done.is_set()
                if path.is_file():
                    with path.open('rb') as log:
                        log.seek(position)
                        chunk = log.read(256 * 1024)
                        position = log.tell()
                    parts = (pending + chunk).replace(b'\r', b'\n').split(b'\n')
                    pending = parts.pop()
                    for line in parts:
                        step = load_log_step(line.decode('utf8', 'replace'))
                        if step:
                            progress(step)
                    if len(chunk) == 256 * 1024:
                        continue
                if finished:
                    break
                done.wait(1)
        except Exception:
            logging.exception('Unable to read vLLM loading stages')
    watcher = threading.Thread(target=follow, daemon=True)
    watcher.start()
    try:
        yield
    finally:
        done.set()
        watcher.join()

def check_host_memory(files, check):
    """Lazy GPU loading needs host staging, not a full CPU checkpoint copy.

    Keep one largest shard plus 6 GiB for the worker and temporary buffers,
    with an 8 GiB floor. This is a conservative estimate, not a peak guarantee.
    GPU/KV budgets remain enforced separately by the manager and vLLM.
    """
    largest = max((f['size'] for f in files if f['name'].endswith('.safetensors')), default=0)
    needed = max(8*GIB, largest+6*GIB)
    available = check.get('memory_available_kib', 0)*1024
    if available <= 0:
        raise ValueError('无法读取 WSL 可用主存，未开始加载')
    if available < needed:
        raise ValueError(f'WSL 可用主存不足：可用 {available/GIB:.2f} GiB，需要约 {needed/GIB:.2f} GiB（最大分片 + 加载余量；GPU/KV 另行检查）')
    return needed

def check_cache_disk(required, free):
    needed = required+8*GIB
    if free < needed:
        raise ValueError(f'工作空间磁盘空间不足以建立 WSL 缓存：可用 {free/GIB:.2f} GiB，需要 {needed/GIB:.2f} GiB，尚缺 {(needed-free)/GIB:.2f} GiB（模型副本 + 8 GiB 预留；未删除源文件或旧缓存）')

def selected(profile):
    return profile.get('parameters', {}).get('model_engine') == 'vLLM'

def linux_path(path):
    p = Path(path).resolve()
    if len(p.drive) != 2 or p.drive[1] != ':':
        raise ValueError('vLLM 要求本机盘符路径')
    return '/mnt/'+p.drive[0].lower()+'/'+p.as_posix()[3:]

def manifest(root, model):
    directory = (Path(root)/model['path']).resolve()
    shared = (Path(root)/'shared').resolve()
    if not directory.is_relative_to(shared) or not directory.is_dir():
        raise ValueError('vLLM 只加载 shared 内的完整模型目录')
    files = []
    for path in sorted(directory.iterdir()):
        if path.is_file() and path.suffix in {'.safetensors','.json','.model','.txt','.jinja','.tiktoken'}:
            if path.is_symlink() or not path.resolve().is_relative_to(shared):
                raise ValueError('vLLM 缓存不接受指向模型库外部的文件')
            st = path.stat()
            files.append({'name':path.name, 'size':st.st_size, 'mtime_ns':st.st_mtime_ns})
    if not any(f['name'].endswith('.safetensors') for f in files) or not any(f['name']=='config.json' for f in files):
        raise ValueError('vLLM 需要 safetensors 权重和 config.json')
    data = {'source':str(directory), 'files':files}
    key = hashlib.sha256(json.dumps(data,sort_keys=True).encode()).hexdigest()
    return directory, data, key

class Vllm:
    def __init__(self, root):
        self.root = Path(root).resolve()
        self.directory = self.root/'data/vllm'
        self.directory.mkdir(parents=True, exist_ok=True)
        self.record = self.directory/'state.json'
        self.lock = threading.RLock()

    def command(self, action, config=None):
        args = ['wsl.exe','--distribution',DISTRO,'--user','root','--exec',
                '/usr/bin/python3',linux_path(Path(__file__).with_name('vllm_linux.py')),action]
        if config: args.append(linux_path(config))
        return args

    def call(self, action, config=None, timeout=40):
        result = subprocess.run(self.command(action,config), stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, timeout=timeout,
                                creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        if result.returncode:
            raise RuntimeError('WSL vLLM: '+result.stderr.decode('utf-8',errors='replace')[-1800:])
        return json.loads(result.stdout.decode('utf-8').strip())

    def api_key(self, admin=False):
        private = self.root/'configs/private'
        if admin:
            login = read_json(private/'xinference-login.json',{})
            return adapters.management_login(ENDPOINT,{k:login[k] for k in ('username','password')})
        access = read_json(private/'xinference-access.json',{})
        if access.get('endpoint',ENDPOINT).rstrip('/') != ENDPOINT:
            raise ValueError('Xinference 认证地址不匹配')
        return access.get('api_key')

    def status(self):
        installed = read_json(self.root/'configs/backends.json',{}).get('vllm',{})
        state = read_json(self.record,{})
        service = {'installed':bool(installed.get('ready')), 'version':installed.get('version'),
                   'managed':False, 'phase':'stopped','log':str(self.root/'data/vllm.log')}
        result = {'endpoint':ENDPOINT,'online':False,'models':[],'service':service,
                  'message':'Xinference 管理的 WSL vLLM · Transformers 备用',
                  'checked_at':time.time()}
        try:
            models = adapters.probe('xinference',ENDPOINT,self.api_key())['models']
            result.update(online=True,models=[m for m in models if m.get('model_engine','').lower()=='vllm'])
            service.update(managed=bool(result['models']),phase='running' if result['models'] else 'ready',
                           uid=result['models'][0]['id'] if result['models'] else None)
        except Exception as exc:
            result['message']=str(exc)[:400]
        return result

    def start(self, model, profile, progress=lambda message:None):
        with self.lock:
            before = self.status()
            if before['models']:
                raise ValueError('vLLM 当前已有模型或正在启动；请先停止该模型')
            parameters = profile['parameters']
            progress('正在核对权重清单与 WSL 内存')
            directory, data, key = manifest(self.root,model)
            required = sum(f['size'] for f in data['files'])
            check = self.call('check')
            check_host_memory(data['files'], check)
            progress('权重清单与 WSL 内存检查通过，正在检查本地缓存')
            config = {'root':linux_path(self.root),'manifest':data,'cache_key':key,'uid':profile['uid'],'model_id':model['id'],
                      'context_length':parameters.get('context_length',4096),
                      'request_limits':parameters.get('request_limits',2),
                      'kv_cache_gib':parameters.get('kv_cache_gib',1),
                      'enable_thinking':parameters.get('enable_thinking',False),
                      'reasoning_content':parameters.get('reasoning_content',False),
                      'log':linux_path(self.root/'data/vllm.log')}
            config_path = self.directory/'launch.json'
            atomic_json(config_path,config)
            cached = self.call('cache-status',config_path)
            started = time.monotonic()
            if not cached['cached']:
                check_cache_disk(required, shutil.disk_usage(self.root).free)
                progress('正在创建 WSL 原生缓存；首次复制完成后后续加载会复用')
                with (self.directory/'cache-transfer.log').open('ab') as log:
                    proc = subprocess.Popen(self.command('cache',config_path),
                         stdin=subprocess.PIPE,stdout=log,stderr=log,
                         creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
                    try:
                        with tarfile.open(fileobj=proc.stdin,mode='w|',bufsize=1024*1024) as archive:
                            for f in data['files']:
                                path = directory/f['name']
                                st = path.stat()
                                if (st.st_size,st.st_mtime_ns)!=(f['size'],f['mtime_ns']):
                                    raise ValueError('源模型发生变化，请重新扫描')
                                archive.add(path,arcname=f['name'],recursive=False)
                        proc.stdin.close()
                        if proc.wait(timeout=120):
                            raise RuntimeError('WSL 缓存复制失败，详见 data/vllm/cache-transfer.log')
                    except BaseException:
                        proc.kill()
                        proc.wait()
                        raise
                if manifest(self.root,model)[2] != key:
                    raise ValueError('复制期间源模型发生变化，请重新扫描后重试')
            cache_seconds = time.monotonic()-started
            progress('已命中 WSL 权重缓存' if cached['cached'] else '缓存已建立，源文件清单复核通过')
            launch = time.monotonic()
            # Save ownership intent first so a desktop restart can recover lifecycle.
            atomic_json(self.record,{'active':True,'uid':profile['uid'],'model_id':model['id']})
            from services import Services
            if not before['online']:
                Services(self.root).start('xinference')
                deadline = time.monotonic()+180
                while time.monotonic()<deadline:
                    if self.status()['online']: break
                    time.sleep(2)
                else: raise RuntimeError('Xinference 管理接口启动超时')
            atomic_json(self.directory/'worker.json',{'active':True})
            progress('正在启动 WSL Worker 并等待注册')
            self.call('start',config_path)
            admin = self.api_key(admin=True)
            deadline = time.monotonic()+240
            while time.monotonic()<deadline:
                try:
                    workers = adapters.request(ENDPOINT,'/v1/workers',api_key=admin,timeout=15)
                    if any(w.get('work-ip')==WORKER for w in workers): break
                except RuntimeError:
                    # A restarting worker may remain in the supervisor until its heartbeat expires.
                    pass
                if not self.call('status')['managed']:
                    raise RuntimeError('Xinference WSL Worker 启动失败，详见 data/vllm.log')
                time.sleep(2)
            else: raise RuntimeError('WSL Worker 注册超时，检查 WSL 镜像网络')
            try:
                progress('Worker 注册已确认，正在检查 Windows 内存保护基线')
                payload = adapters.launch_payload(profile,cached['path'])
                from vllm_load_guard import LoadGuard
                with LoadGuard(self.root, fp8=str(model.get('quantization', '')).upper().startswith('FP8')):
                    progress('内存保护基线通过，正在加载 vLLM 模型')
                    with observe_load_log(self.root/'data/vllm.log', progress):
                        adapters.request(ENDPOINT,'/v1/models','POST',payload,timeout=1200,api_key=admin)
                    progress('加载请求已返回，正在核对在线模型 UID')
                    live = self.status()
                    if not any(m.get('id')==profile['uid'] for m in live['models']):
                        raise RuntimeError('Xinference 未返回已启动的 vLLM 模型')
                    progress(f"已确认 UID {profile['uid']} 在线，正在释放权重文件缓存")
                    self.call('release-cache',config_path,timeout=60)
                result = {'verified':True,'endpoint':ENDPOINT+'/v1','cache_hit':cached['cached'],
                          'cache_seconds':round(cache_seconds,3),
                          'load_seconds':round(time.monotonic()-launch,3),'worker':WORKER}
                atomic_json(self.directory/'last-start.json',result)
                return result
            except BaseException:
                atomic_json(self.record,{'active':False})
                raise

    def stop(self, uid=None):
        with self.lock:
            uid = uid or read_json(self.record,{}).get('uid')
            live = self.status()
            if not live['online']:
                raise RuntimeError('Xinference 未连接，无法确认模型卸载状态')
            if uid and any(m.get('id')==uid for m in live['models']):
                adapters.unload(ENDPOINT,uid,api_key=self.api_key(admin=True))
            atomic_json(self.record,{'active':False})
            return {'stopped':True}
