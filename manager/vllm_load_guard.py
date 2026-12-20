"""Independent Windows watchdog for the dedicated WSL model-loading phase."""
import ctypes
import json
import subprocess
import sys
import time
import uuid
from pathlib import Path

GIB = 1024**3
class Memory(ctypes.Structure):
    _fields_ = [('length', ctypes.c_uint32), ('load', ctypes.c_uint32)] + [(n, ctypes.c_uint64) for n in ('total','available','commit_limit','commit_available','vtotal','vfree','extended')]

def sample():
    m = Memory(); m.length = ctypes.sizeof(m)
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m)):
        raise RuntimeError('Windows memory telemetry failed')
    return {'physical_free_gib':m.available/GIB, 'commit_free_gib':m.commit_available/GIB,
            'commit_used_gib':(m.commit_limit-m.commit_available)/GIB}

def unsafe(m, fp8=False):
    # FP8 stages tensors one shard at a time and releases source pages after CUDA sync.
    physical_floor = 8 if fp8 else 24
    return m['physical_free_gib'] < physical_floor or m['commit_free_gib'] < 32

def put(path, data):
    tmp = path.with_suffix(path.suffix+'.tmp')
    tmp.write_text(json.dumps(data),encoding='utf-8'); tmp.replace(path)

def run(folder, force_test=False, fp8=False):
    folder=Path(folder)
    initial=sample()
    minimum = 28 if fp8 else 32
    if initial['physical_free_gib'] < minimum or initial['commit_free_gib'] < 48:
        put(folder/'result.json',{'aborted':False,'error':f'安全基线不足：至少需要 {minimum} GiB 可用物理内存与 48 GiB 提交余量', **initial})
        return
    started=time.monotonic()
    put(folder/'ready.json',initial)
    with (folder/'samples.jsonl').open('w',encoding='utf-8') as log:
        while not (folder/'stop').exists():
            reason=None
            try:
                m=sample(); elapsed=time.monotonic()-started
                log.write(json.dumps({'elapsed':elapsed,**m})+'\n');log.flush()
                if unsafe(m, fp8):
                    reason = (f"Windows 内存保护触发：可用物理内存 {m['physical_free_gib']:.2f} GiB"
                              f"（下限 {8 if fp8 else 24}），提交余量 {m['commit_free_gib']:.2f} GiB（下限 32）")
                elif elapsed>1200: reason='加载超过 1200 秒保护时限'
                elif force_test and elapsed>2: reason='无模型中止机制测试'
            except Exception as exc:
                reason='内存监控失败：'+str(exc)
            if reason:
                put(folder/'result.json',{'aborted':True,'reason':reason})
                try:
                    result=subprocess.run(['wsl.exe','--terminate','ModelDesk-vLLM'],capture_output=True,timeout=20,creationflags=0x08000000)
                    put(folder/'result.json',{'aborted':True,'reason':reason,'terminate_exit':result.returncode})
                except Exception as exc:
                    put(folder/'result.json',{'aborted':True,'reason':reason,'termination_error':str(exc)})
                return
            time.sleep(.5)
    put(folder/'result.json',{'aborted':False,'completed':True})

class LoadGuard:
    def __init__(self, root, fp8=False):
        self.fp8 = fp8
        self.folder=Path(root)/'data/vllm/load-guards'/uuid.uuid4().hex
    def __enter__(self):
        self.folder.mkdir(parents=True)
        args = [sys.executable,str(Path(__file__).resolve()),str(self.folder)]
        if self.fp8:
            args.append('--fp8')
        self.proc=subprocess.Popen(args,creationflags=0x08000000)
        deadline=time.monotonic()+10
        while not (self.folder/'ready.json').exists():
            if self.proc.poll() is not None or time.monotonic()>deadline:
                (self.folder/'stop').touch()
                self.proc.wait(timeout=25)
                result_path = self.folder/'result.json'
                if result_path.exists():
                    result = json.loads(result_path.read_text(encoding='utf-8'))
                    if result.get('error'):
                        raise RuntimeError(result['error'])
                raise RuntimeError('独立内存保护未就绪，禁止加载：'+str(self.folder))
            time.sleep(.1)
        return self
    def __exit__(self, typ, exc, tb):
        (self.folder/'stop').touch()
        self.proc.wait(timeout=25)
        path=self.folder/'result.json'
        if not path.exists(): raise RuntimeError('内存保护异常退出，请检查 '+str(self.folder))
        result=json.loads(path.read_text(encoding='utf-8'))
        if result.get('aborted'):
            raise RuntimeError(result['reason']+'；已请求停止专用 WSL，详见 '+str(self.folder)) from exc
        if not result.get('completed'): raise RuntimeError('内存保护未正常完成')

if __name__=='__main__': run(sys.argv[1], '--force-test' in sys.argv, '--fp8' in sys.argv)
