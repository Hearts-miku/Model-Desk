"""Local backend lifecycle. A guardian owns a Windows Job, never arbitrary PIDs."""
from __future__ import annotations
import argparse
import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import threading
import time

from core import atomic_json, read_json

PORTS = {'xinference': 9997, 'comfyui': 8188}


def process_stamp(pid):
    """PID plus creation time prevents adopting a recycled process ID."""
    if os.name != 'nt':
        return None
    k = ctypes.WinDLL('kernel32', use_last_error=True)
    k.OpenProcess.restype = wintypes.HANDLE
    k.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    k.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4
    k.CloseHandle.argtypes = [wintypes.HANDLE]
    h = k.OpenProcess(0x1000, False, int(pid))
    if not h:
        return None
    try:
        a, b, c, d = (wintypes.FILETIME() for _ in range(4))
        if not k.GetProcessTimes(h, ctypes.byref(a), ctypes.byref(b), ctypes.byref(c), ctypes.byref(d)):
            return None
        return (a.dwHighDateTime << 32) | a.dwLowDateTime
    finally:
        k.CloseHandle(h)


class Services:
    def __init__(self, root):
        self.root = Path(root).resolve()
        self.directory = self.root / 'data' / 'services'
        self.directory.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()

    def validate(self, kind):
        if kind not in PORTS:
            raise ValueError('未知后端')

    def status(self, kind):
        self.validate(kind)
        installed = read_json(self.root / 'configs' / 'backends.json', {}).get(kind, {})
        state = read_json(self.directory / (kind + '.json'), {})
        alive = bool(state.get('pid') and state.get('stamp') and process_stamp(state['pid']) == state['stamp'])
        return {'installed': bool(installed.get('ready')), 'version': installed.get('version'),
                'managed': alive, 'pid': state.get('pid') if alive else None,
                'log': str(self.root / 'data' / (kind + '.log')),
                'phase': state.get('phase', 'stopped') if alive else 'stopped'}

    def start(self, kind):
        self.validate(kind)
        with self.lock:
            status = self.status(kind)
            if not status['installed']:
                raise ValueError('后端尚未安装完成')
            if status['managed']:
                return status
            python = self.root / 'tools' / 'python' / 'python.exe'
            if kind == 'comfyui':
                source = Path(__file__).with_name('comfy_control.py')
                if source.is_file():
                    plugin = self.root/'data/comfyui/custom_nodes/modeldesk_control/__init__.py'
                    plugin.parent.mkdir(parents=True, exist_ok=True)
                    plugin.write_bytes(source.read_bytes())
            with (self.root / 'data' / (kind + '-guardian.log')).open('ab') as output:
                process = subprocess.Popen([str(python), str(Path(__file__).resolve()), '--root', str(self.root), '--run', kind],
                                 cwd=self.root, stdin=subprocess.DEVNULL, stdout=output, stderr=output,
                                 creationflags=subprocess.CREATE_NO_WINDOW, close_fds=True)
            threading.Thread(target=process.wait, daemon=True, name=kind+'-reaper').start()
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                status = self.status(kind)
                if status['managed']:
                    return status
                time.sleep(.2)
            raise RuntimeError('启动守护进程失败，请查看 ' + kind + '-guardian.log')

    def stop(self, kind):
        self.validate(kind)
        with self.lock:
            if not self.status(kind)['managed']:
                raise ValueError('此后端不由 Model Desk 管理，不能停止外部进程')
            if kind == 'xinference' and (self.root/'data/vllm/worker.json').exists():
                from vllm_backend import Vllm
                Vllm(self.root).call('stop',timeout=45)
                (self.root/'data/vllm/worker.json').unlink(missing_ok=True)
            state = read_json(self.directory / (kind + '.json'), {})
            atomic_json(self.directory / (kind + '.stop.json'), {'nonce': state['nonce']})
            deadline = time.monotonic() + 20
            while time.monotonic() < deadline:
                if not self.status(kind)['managed']:
                    return {'stopped': True}
                time.sleep(.2)
            raise RuntimeError('停止尚未完成，请查看后端日志')


def environment(root):
    env = dict(os.environ)
    env.update({'PYTHONUTF8': '1', 'PYTHONUNBUFFERED': '1',
                'HF_HOME': str(root / 'cache' / 'huggingface'),
                'HF_HUB_OFFLINE': '1', 'TRANSFORMERS_OFFLINE': '1', 'HF_HUB_DISABLE_TELEMETRY': '1',
                'MODELSCOPE_CACHE': str(root / 'cache' / 'modelscope'), 'MODELSCOPE_OFFLINE': '1',
                'XINFERENCE_HOME': str(root / 'xinference'), 'XINFERENCE_ENABLE_VIRTUAL_ENV': '0',
                'XINFERENCE_DISABLE_METRICS': '0', 'DO_NOT_TRACK': '1',
                'UV_CACHE_DIR': str(root / 'cache' / 'uv')})
    # Actor ports are also protected; only this process family receives the secret.
    env['XOSCAR_AUTH_KEY'] = secrets.token_hex(32)
    return env


def run_guardian(root, kind):
    import msvcrt
    service = Services(root)
    service.validate(kind)
    lock_file = (service.directory / (kind + '.lock')).open('a+b')
    lock_file.seek(0)
    try:
        msvcrt.locking(lock_file.fileno(), msvcrt.LK_NBLCK, 1)
    except OSError:
        lock_file.close()
        return
    state_path = service.directory / (kind + '.json')
    stop_path = service.directory / (kind + '.stop.json')
    state = {'pid': os.getpid(), 'stamp': process_stamp(os.getpid()), 'nonce': secrets.token_hex(32), 'phase': 'starting'}
    # Assign the guardian itself BEFORE spawning, so descendants inherit the Job.
    # No race where an engine could create children outside the Job.
    k = ctypes.WinDLL('kernel32', use_last_error=True)
    k.CreateJobObjectW.restype = wintypes.HANDLE
    k.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    k.GetCurrentProcess.restype = wintypes.HANDLE
    k.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    k.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    # JOBOBJECT_EXTENDED_LIMIT_INFORMATION: BasicLimitInformation.LimitFlags at offset 16.
    info = ctypes.create_string_buffer(144)
    ctypes.c_uint32.from_buffer(info, 16).value = 0x2000  # KILL_ON_JOB_CLOSE
    job = k.CreateJobObjectW(None, None)
    if not job or not k.SetInformationJobObject(job, 9, info, len(info)) or not k.AssignProcessToJobObject(job, k.GetCurrentProcess()):
        raise ctypes.WinError(ctypes.get_last_error())
    atomic_json(state_path, state)
    folder = root / 'tools' / 'backends' / kind
    python = folder / 'env' / 'python.exe'
    command = [str(python), '-u', '-X', 'utf8', str(folder / 'launch.py')]
    log_path = root / 'data' / (kind + '.log')
    # Rotate between runs, retaining the last three complete sessions.
    for index in (2, 1):
        previous = log_path.with_suffix('.log.' + str(index))
        if previous.exists():
            previous.replace(log_path.with_suffix('.log.' + str(index + 1)))
    if log_path.exists():
        for attempt in range(30):
            try:
                log_path.replace(log_path.with_suffix('.log.1'))
                break
            except PermissionError:
                if attempt == 29: raise
                time.sleep(.2)
    try:
        with log_path.open('ab', buffering=0) as output:
            child = subprocess.Popen(command, cwd=folder, env=environment(root), stdin=subprocess.DEVNULL,
                                     stdout=output, stderr=output, creationflags=subprocess.CREATE_NO_WINDOW)
            state.update(phase='running', child_pid=child.pid)
            atomic_json(state_path, state)
            while child.poll() is None:
                if read_json(stop_path, {}).get('nonce') == state['nonce']:
                    state['phase'] = 'stopping'
                    atomic_json(state_path, state)
                    break
                time.sleep(.3)
            state.update(phase='stopped', exit_code=child.poll(), pid=None, stamp=None)
            atomic_json(state_path, state)
    finally:
        lock_file.close()
        # Process exit closes the sole Job handle and reaps its entire child tree.
        os._exit(0)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--root', type=Path, required=True)
    parser.add_argument('--run', choices=list(PORTS), required=True)
    args = parser.parse_args()
    run_guardian(args.root.resolve(), args.run)
