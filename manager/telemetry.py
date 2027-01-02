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

class NvmlReader:
    """Keep one driver session for the lifetime of the monitor thread."""
    def __init__(self):
        self.lib = ctypes.CDLL('nvml.dll', winmode=0x800)  # System32 only
        self.check(self.lib.nvmlInit_v2())

    @staticmethod
    def check(code):
        if code:
            raise RuntimeError(f'NVML error {code}')

    def close(self):
        self.lib.nvmlShutdown()

    def read(self):
        lib = self.lib
        count = ctypes.c_uint()
        self.check(lib.nvmlDeviceGetCount_v2(ctypes.byref(count)))
        result = []
        for index in range(count.value):
            handle = ctypes.c_void_p()
            self.check(lib.nvmlDeviceGetHandleByIndex_v2(index, ctypes.byref(handle)))
            memory = (ctypes.c_ulonglong * 3)()  # total, free, used
            code = lib.nvmlDeviceGetMemoryInfo(handle, memory)
            if code == 3:  # NVML_ERROR_NOT_SUPPORTED on the NPU
                continue
            self.check(code)
            name = ctypes.create_string_buffer(256)
            self.check(lib.nvmlDeviceGetName(handle, name, len(name)))

            def metric(fn, *args):
                values = (ctypes.c_uint * 2)()  # utilization returns GPU and memory
                status = fn(handle, *args, values)
                if status == 3:
                    return None
                self.check(status)
                return values[0]

            power = metric(lib.nvmlDeviceGetPowerUsage)
            result.append(dict(index=str(index), name=name.value.decode('utf8', 'replace'),
                               total_bytes=memory[0], free_bytes=memory[1], used_bytes=memory[2],
                               utilization=metric(lib.nvmlDeviceGetUtilizationRates),
                               temperature=metric(lib.nvmlDeviceGetTemperature, 0),
                               power_w=None if power is None else power / 1000,
                               clock_graphics_mhz=metric(lib.nvmlDeviceGetClockInfo, 0)))
        if not result:
            raise RuntimeError('No NVML GPU')
        return result


class Telemetry:
    def __init__(self, root):
        self.root = root
        self.previous = None
        self.reader = None
        self.retry_at = 0
        self.recent = ()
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
            sample['gpus'] = self.read_gpus()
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
        gpu = next(iter(sample['gpus']), {})
        point = dict(ts=sample['ts'], cpu=sample.get('cpu_percent'),
                     used=gpu.get('used_bytes'), total=gpu.get('total_bytes'),
                     utilization=gpu.get('utilization'), power=gpu.get('power_w'))
        self.recent = (*self.recent[-59:], point)
        self.sample = sample
        return sample

    def read_gpus(self):
        if time.monotonic() >= self.retry_at:
            try:
                if self.reader is None:
                    self.reader = NvmlReader()
                return self.reader.read()
            except (OSError, AttributeError, RuntimeError):
                if self.reader is not None:
                    self.reader.close()
                    self.reader = None
                self.retry_at = time.monotonic() + 60
        gpus = []
        query = 'index,name,memory.total,memory.used,memory.free,utilization.gpu,temperature.gpu,power.draw,clocks.current.graphics'
        output = run(['nvidia-smi.exe', '--query-gpu='+query, '--format=csv,noheader,nounits'])
        for row in csv.reader(io.StringIO(output)):
            if len(row) != 9: continue
            idx, name, total, used, free, util, temp, power, graphics_clock = row
            if number(total) is None: continue  # NPU does not expose a GPU memory pool.
            gpus.append({'index':idx.strip(), 'name':name.strip(), 'total_bytes':number(total)*1024**2, 'used_bytes':number(used)*1024**2 if number(used) is not None else None, 'free_bytes':number(free)*1024**2 if number(free) is not None else None, 'utilization':number(util), 'temperature':number(temp), 'power_w':number(power), 'clock_graphics_mhz':number(graphics_clock)})
        return gpus
