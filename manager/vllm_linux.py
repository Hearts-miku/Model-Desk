"""Linux half of the dedicated WSL vLLM adapter. No network or package installs."""
import fcntl
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tarfile
import time
import uuid

BASE = Path('/opt/modeldesk')
CACHE = BASE/'models'
STATE = BASE/'engine.json'

def read(path, default=None):
    try:
        return json.loads(Path(path).read_text())
    except FileNotFoundError:
        return default

def write(path, value):
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(value))
    tmp.replace(path)

def owned(state):
    marker = ('MODELDESK_VLLM_OWNER='+state.get('owner', '')).encode()
    if not state.get('owner'):
        return []
    result = []
    for proc in Path('/proc').glob('[0-9]*'):
        try:
            if marker in (proc/'environ').read_bytes().split(b'\0'):
                # Zombies have no usable environment and are excluded.
                result.append(int(proc.name))
        except (OSError, PermissionError):
            pass
    return result

def status():
    state = read(STATE, {}) or {}
    pids = owned(state)
    return {**state, 'managed':bool(pids), 'pids':pids}

def cache_path(config):
    key = config['cache_key']
    if len(key) != 64 or any(c not in '0123456789abcdef' for c in key):
        raise ValueError('Invalid cache fingerprint')
    return CACHE/key

def cache_ready(config):
    path = cache_path(config)
    manifest = read(path/'modeldesk-cache.json', {})
    return manifest == config['manifest'] and all(
        (path/f['name']).is_file() and (path/f['name']).stat().st_size == f['size']
        for f in config['manifest']['files'])

def release_cache(config):
    path = cache_path(config)
    for item in path.glob('*.safetensors'):
        with item.open('rb') as stream:
            os.fsync(stream.fileno())
            os.posix_fadvise(stream.fileno(),0,0,os.POSIX_FADV_DONTNEED)
    return {'released_file_cache':True}

def populate(config):
    target = cache_path(config)
    if cache_ready(config):
        return {'cached':True, 'path':str(target)}
    total = sum(f['size'] for f in config['manifest']['files'])
    CACHE.mkdir(parents=True, exist_ok=True)
    if shutil.disk_usage(CACHE).free < total + 8*1024**3:
        raise RuntimeError('WSL 缓存空间不足，至少需要权重大小再加 8 GiB；未删除任何已有缓存')
    temp = CACHE/(config['cache_key']+'.partial')
    if temp.exists():
        shutil.rmtree(temp)  # Exact managed partial directory, never source weights.
    temp.mkdir()
    expected = {f['name']:f['size'] for f in config['manifest']['files']}
    seen = set()
    started = time.monotonic()
    try:
        with tarfile.open(fileobj=sys.stdin.buffer, mode='r|') as archive:
            for member in archive:
                if (not member.isfile() or member.name not in expected or member.name in seen
                        or member.size != expected[member.name]
                        or Path(member.name).name != member.name):
                    raise ValueError('Unexpected cache archive entry')
                with archive.extractfile(member) as src, (temp/member.name).open('wb') as dst:
                    shutil.copyfileobj(src, dst, 8*1024**2)
                    dst.flush()
                    os.fsync(dst.fileno())
                    os.posix_fadvise(dst.fileno(),0,0,os.POSIX_FADV_DONTNEED)
                seen.add(member.name)
        if seen != set(expected):
            raise ValueError('Incomplete model cache')
        write(temp/'modeldesk-cache.json', config['manifest'])
        if target.exists():
            shutil.rmtree(target)
        temp.rename(target)
        return {'cached':False, 'path':str(target), 'copy_seconds':time.monotonic()-started,
                'bytes':total}
    except BaseException:
        shutil.rmtree(temp, ignore_errors=True)
        raise

def start(config):
    current = status()
    if current['managed']:
        return current
    if not cache_ready(config):
        raise RuntimeError('WSL 模型缓存尚未完成')
    subprocess.run(['/opt/vllm-env/bin/python', str(Path(__file__).with_name('vllm_shard_patch.py'))], check=True, stdout=subprocess.DEVNULL, timeout=30)
    env = dict(os.environ)
    owner = uuid.uuid4().hex
    env['MODELDESK_VLLM_OWNER'] = owner
    args = ['/opt/xinference-worker-env/bin/python',
            str(Path(__file__).with_name('xinference_worker.py')), config['root']]
    log = Path(config['log'])
    log.parent.mkdir(parents=True, exist_ok=True)
    with log.open('ab', buffering=0) as output:
        process = subprocess.Popen(args, env=env, stdin=subprocess.DEVNULL,
                                   stdout=output, stderr=output, start_new_session=True)
    state = {'owner':owner, 'pid':process.pid, 'uid':config['uid'],
             'model_id':config['model_id'], 'cache_key':config['cache_key'],
             'started_at':time.time(), 'args':args, 'role':'xinference-worker'}
    write(STATE, state)
    return state

def stop():
    state = read(STATE, {}) or {}
    for sig, duration in ((signal.SIGTERM,15), (signal.SIGKILL,5)):
        for pid in owned(state):
            try:
                os.kill(pid,sig)
            except ProcessLookupError:
                pass
        deadline = time.monotonic()+duration
        while owned(state) and time.monotonic()<deadline:
            time.sleep(.2)
        if not owned(state):
            if state.get('cache_key'):
                release_cache(state)
            STATE.unlink(missing_ok=True)
            return {'stopped':True}
    raise RuntimeError('vLLM 子进程未全部退出，保留所有权记录以便重试')

def main():
    BASE.mkdir(parents=True, exist_ok=True)
    command = sys.argv[1]
    config = read(sys.argv[2]) if len(sys.argv)>2 else None
    if command == 'status':
        result = status()
    else:
        with (BASE/'operation.lock').open('w') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            if command == 'cache-status':
                result = {'cached':cache_ready(config), 'path':str(cache_path(config))}
            elif command == 'cache': result = populate(config)
            elif command == 'release-cache': result = release_cache(config)
            elif command == 'start': result = start(config)
            elif command == 'stop': result = stop()
            elif command == 'check':
                memory = {line.split(':', 1)[0]: int(line.split()[1])
                          for line in Path('/proc/meminfo').read_text().splitlines()
                          if line.startswith(('MemTotal:', 'MemAvailable:'))}
                result = {'python':Path('/opt/vllm-env/bin/vllm').is_file(),
                          'memory_kib':memory.get('MemTotal', 0),
                          'memory_available_kib':memory.get('MemAvailable', 0)}
            else: raise ValueError('Unknown command')
    print(json.dumps(result), flush=True)

if __name__ == '__main__':
    main()
