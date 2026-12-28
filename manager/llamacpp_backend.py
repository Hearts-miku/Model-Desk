"""Route local GGUF assets to the native Windows Xinference llama.cpp worker."""
import json
import subprocess
import time
from pathlib import Path
import adapters
from core import atomic_json
from model_roots import model_path

WORKER = '127.0.0.1:19982'


def loading_reserves(system_reserve_gib):
    return max(8, system_reserve_gib), max(16, system_reserve_gib)

def control(root, action, timeout=45):
    p = subprocess.run([str(Path(root)/'tools/backends/llama.cpp/windows-env/python.exe'),
        str(Path(root)/'tools/backends/llama.cpp/windows-adapter/control.py'),action],
        capture_output=True,timeout=timeout,creationflags=0x08000000)
    if p.returncode:
        raise RuntimeError('llama.cpp Worker 操作失败：'+p.stderr.decode(errors='replace')[-800:])
    return json.loads(p.stdout.decode())

def launch(root, endpoint, profile, path, admin, progress=lambda message:None, *, system_reserve_gib=16):
    root=Path(root).resolve()
    path = model_path(root, path, shared_only=True)
    if not path.is_file() or path.suffix.lower()!='.gguf':
        raise ValueError('llama.cpp 仅加载本地模型目录内的 GGUF 文件')
    if endpoint!='http://127.0.0.1:9997':
        raise ValueError('专用 llama.cpp Worker 使用本机 9997 管理接口')
    payload=adapters.launch_payload(profile,path,root=root)
    before=adapters.probe('xinference',endpoint,admin)['models']
    if any(m.get('id') == profile['uid'] for m in before):
        raise ValueError('该 UID 已在后端运行；请先卸载或核对配置')
    progress('GGUF 路径与模型 UID 已核对，正在等待 Worker 注册')
    control(root,'start')
    deadline=time.monotonic()+180
    while time.monotonic()<deadline:
        if any(w.get('work-ip')==WORKER for w in adapters.request(endpoint,'/v1/workers',api_key=admin,timeout=15)):
            break
        if not control(root,'status')['managed']: raise RuntimeError('llama.cpp Worker 已退出')
        time.sleep(2)
    else: raise RuntimeError('llama.cpp Worker 注册超时')
    physical_reserve, commit_reserve = loading_reserves(system_reserve_gib)
    estimate = profile['memory_estimate']
    payload['modeldesk_loading_memory'] = {
        'physical_gib': physical_reserve + estimate['host_loading_gib'],
        'commit_gib': commit_reserve + estimate['commit_gib'],
    }
    progress('Worker 注册已确认，正在加载 GGUF 并监测该模型的内存使用')
    started=time.monotonic()
    result=adapters.request(endpoint,'/v1/models','POST',payload,timeout=1200,api_key=admin)
    atomic_json(root/'data/llamacpp-worker/last-start.json',{'load_seconds':round(time.monotonic()-started,3),'uid':profile['uid'],'worker':WORKER})
    return result
