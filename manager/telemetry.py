"""Read-only Windows telemetry. Missing measurements are null, never invented."""
import csv
import ctypes
from ctypes import wintypes
import io
import json
import shutil
import subprocess
import time
from gpu_memory import WindowsGpuMemory

CREATE_NO_WINDOW = 0x08000000

class MemoryStatus(ctypes.Structure):
    _fields_ = [('length', wintypes.DWORD), ('load', wintypes.DWORD)] + [(n, ctypes.c_ulonglong) for n in ('total_physical','available_physical','total_page','available_page','total_virtual','available_virtual','extended')]

def run(args, timeout=8):
    p = subprocess.run(args, capture_output=True, timeout=timeout, creationflags=CREATE_NO_WINDOW)
    if p.returncode:
        raise RuntimeError(p.stderr.decode('utf-8', errors='replace').strip()[:400] or f'exit {p.returncode}')
    return p.stdout.decode('utf-8-sig', errors='replace')

def number(raw):
    try: return float(raw.strip())
    except (TypeError, ValueError): return None

class Telemetry:
    def __init__(self, root):
        self.root = root
        self.previous = None
        self.gpu_memory = None
        self.known_uma = False
        self.hardware = {'physical_total_bytes': None, 'cpu': None, 'os': None}
        self.sample = {'ts': 0, 'gpus': [], 'errors': ['等待首次硬件采样']}

    def identify(self):
        try:
            script = "[Console]::OutputEncoding=[Text.UTF8Encoding]::new(); $m=Get-CimInstance Win32_PhysicalMemory; $c=Get-CimInstance Win32_Processor; $o=Get-CimInstance Win32_OperatingSystem; @{physical_total_bytes=($m|Measure-Object Capacity -Sum).Sum;cpu=($c.Name -join ', ');cores=($c|Measure-Object NumberOfCores -Sum).Sum;os=$o.Caption;architecture=$o.OSArchitecture}|ConvertTo-Json -Compress"
            self.hardware = json.loads(run(['powershell.exe','-NoProfile','-NonInteractive','-Command',script], 20))
        except Exception as exc:
            self.hardware['error'] = str(exc)

    def collect(self):
        sample = {'ts': time.time(), 'gpus': [], 'errors': []}
        try:
            status = MemoryStatus()
            status.length = ctypes.sizeof(status)
            if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
                raise OSError('GlobalMemoryStatusEx failed')
            sample['system_memory'] = {'total_bytes': status.total_physical, 'available_bytes': status.available_physical, 'used_bytes': status.total_physical-status.available_physical,
                                       'commit_limit_bytes': status.total_page, 'commit_available_bytes': status.available_page}
            idle, kernel, user = (ctypes.c_ulonglong() for _ in range(3))
            if not ctypes.windll.kernel32.GetSystemTimes(ctypes.byref(idle), ctypes.byref(kernel), ctypes.byref(user)):
                raise OSError('GetSystemTimes failed')
            current = (idle.value, kernel.value+user.value)
            delta = current[1]-self.previous[1] if self.previous else 0
            sample['cpu_percent'] = max(0, min(100, 100*(1-(current[0]-self.previous[0])/delta))) if delta else None
            self.previous = current
        except Exception as exc:
            sample['errors'].append(str(exc))
        try:
            query = 'index,name,memory.total,memory.used,memory.free,utilization.gpu,temperature.gpu,power.draw,clocks.current.graphics'
            output = run(['nvidia-smi.exe', '--query-gpu='+query, '--format=csv,noheader,nounits'])
            for row in csv.reader(io.StringIO(output)):
                if len(row) != 9: continue
                idx, name, total, used, free, util, temp, power, graphics_clock = row
                if number(total) is None: continue  # NPU does not expose a GPU memory pool.
                sample['gpus'].append({'index':idx.strip(), 'name':name.strip(), 'total_bytes':number(total)*1024**2, 'used_bytes':number(used)*1024**2 if number(used) is not None else None, 'free_bytes':number(free)*1024**2 if number(free) is not None else None, 'utilization':number(util), 'temperature':number(temp), 'power_w':number(power), 'clock_graphics_mhz':number(graphics_clock)})
        except Exception as exc:
            sample['errors'].append('GPU: '+str(exc))
        if len(sample['gpus']) == 1:
            gpu = sample['gpus'][0]
            gpu.update(dedicated_total_bytes=gpu['total_bytes'], dedicated_used_bytes=gpu['used_bytes'],
                       dedicated_free_bytes=gpu['free_bytes'], shared_total_bytes=None, shared_used_bytes=None,
                       is_uma=self.known_uma)
            try:
                if self.gpu_memory is None:
                    self.gpu_memory = WindowsGpuMemory()
                extra = self.gpu_memory.read()
                if extra:
                    self.known_uma = True
                    gpu.update(extra)
                    if gpu['shared_used_bytes'] is None:
                        sample['errors'].append('共享内存占用暂不可读，加载预算退回专用显存')
            except Exception as exc:
                sample['errors'].append('共享内存采集不可用，加载预算退回专用显存：'+str(exc))
                if self.gpu_memory:
                    self.gpu_memory.close()
                    self.gpu_memory = None
        try:
            disk = shutil.disk_usage(self.root)
            sample['disk'] = dict(zip(('total_bytes','used_bytes','free_bytes'),disk))
        except OSError as exc:
            sample['errors'].append(str(exc))
        self.sample = sample
        return sample
