"""Windows UMA memory: DXGI capacities and global PDH usage, without a CUDA context.

DXGI CurrentUsage is process-local, so it must never stand in for global usage.
CUDA is used only to verify UMA and obtain the adapter LUID (no allocations).
"""
import ctypes as c
import math
import uuid

GIB = 1024**3


def memory_budget(sample, reserve_system_gib=16):
    """Additional GPU allocation capacity; GPU headroom is applied by the caller."""
    gpu = (sample.get('gpus') or [{}])[0]
    total, free = gpu.get('total_bytes'), gpu.get('free_bytes')
    result = {'total_bytes': total, 'available_bytes': free,
              'shared_available_bytes': 0, 'reserve_system_gib': reserve_system_gib,
              'mode': 'dedicated_only'}
    available = sample.get('system_memory', {}).get('available_bytes')
    if available is not None and available < reserve_system_gib * GIB:
        result['available_bytes'] = 0
    if not gpu.get('is_uma'):
        return result
    mem = sample.get('system_memory', {})
    available, system_total = mem.get('available_bytes'), mem.get('total_bytes')
    if available is None or system_total is None:
        return {**result, 'available_bytes': None, 'mode': 'system_memory_unavailable'}
    reserve = reserve_system_gib * GIB
    # Even a dedicated-only load requires host memory for loading and CPU buffers.
    if available < reserve:
        result['available_bytes'] = 0
    shared_total, shared_used = gpu.get('shared_total_bytes'), gpu.get('shared_used_bytes')
    if any(v is None for v in (total, free, shared_total, shared_used)):
        return result
    dedicated_used = max(gpu.get('dedicated_used_bytes') or 0, gpu.get('dxgi_dedicated_used_bytes') or 0)
    free = min(free, max(0, total-dedicated_used))
    shared_free = max(0, min(shared_total-shared_used, available-reserve))
    capacity = total + min(shared_total, max(0, system_total-reserve))
    usable = free + shared_free if available >= reserve else 0
    # DXGI reports an advisory per-process budget. Permit modest borrowing above
    # it (10%, capped at 8 GiB), still bounded by measured free memory and the
    # system reserve. This is admission headroom, not guaranteed allocation.
    driver_budget = gpu.get('driver_budget_bytes')
    if driver_budget is not None:
        ceiling = driver_budget + min(max(0, driver_budget) * 0.10, 8 * GIB)
        capacity = min(capacity, ceiling)
        usable = min(usable, max(0, ceiling-dedicated_used-shared_used))
    return {**result, 'total_bytes': capacity, 'available_bytes': max(0, usable),
            'shared_available_bytes': shared_free, 'mode': 'uma'}


def check_commit_budget(sample, estimated_gib, reserve_gib=16):
    import time
    available = sample.get('system_memory', {}).get('commit_available_bytes')
    if time.time()-sample.get('ts', 0)>30 or available is None:
        raise ValueError('没有有效的系统提交内存读数，暂不执行加载')
    need = estimated_gib+reserve_gib
    if not math.isfinite(need) or need <= 0:
        raise ValueError('提交内存预算无效')
    if available/GIB < need:
        reserve_note = f'（含系统预留 {reserve_gib:g} GiB）' if reserve_gib else ''
        return f'等待提交内存：剩余 {available/GIB:.1f} GiB，需要 {need:.1f} GiB{reserve_note}；请释放内存或增加分页文件'
    return None


def check_load_budget(sample, estimated_gib, reserve_gpu_gib, reserve_system_gib=16, commit_gib=None,
                      commit_includes_gpu_reserve=False, gpu_included_headroom_gib=0,
                      host_loading_gib=0):
    import time
    if time.time()-sample.get('ts', 0) > 30:
        raise ValueError('没有有效的 GPU 空闲内存读数，暂不执行加载')
    if host_loading_gib:
        # Leave room for host weights and loading buffers before offering UMA
        # pages to the GPU. The system reserve is shared by all running models.
        system = sample.get('system_memory', {})
        host_available = system.get('available_bytes')
        if host_available is None:
            raise ValueError('没有有效的系统物理内存读数，暂不执行加载')
        host_need = reserve_system_gib + host_loading_gib
        if system.get('total_bytes') is not None and host_need > system['total_bytes']/GIB:
            raise ValueError('模型 CPU 侧开销加系统预留超过物理内存总量，请调整启动参数')
        if host_available/GIB < host_need:
            return (f'等待物理内存：剩余 {host_available/GIB:.1f} GiB，需要 {host_need:.1f} GiB'
                    f'（含本次模型 CPU 侧开销 {host_loading_gib:.1f} GiB、系统预留 {reserve_system_gib:g} GiB）')
    else:
        host_need = reserve_system_gib
    budget = memory_budget(sample, host_need)
    free, total = budget['available_bytes'], budget['total_bytes']
    if free is None or total is None:
        raise ValueError('没有有效的 GPU / 系统空闲内存读数，暂不执行加载')
    if (not math.isfinite(gpu_included_headroom_gib)
            or not 0 <= gpu_included_headroom_gib <= estimated_gib):
        raise ValueError('模型已含 GPU 余量无效')
    need = estimated_gib + max(0, reserve_gpu_gib-gpu_included_headroom_gib)
    if gpu_included_headroom_gib:
        need = math.ceil(need*10)/10
    if not math.isfinite(need) or need <= 0:
        raise ValueError('模型 GPU 预算必须为正数')
    if commit_gib is not None:
        commit_reserve = 0 if commit_includes_gpu_reserve else reserve_gpu_gib
        message = check_commit_budget(sample, commit_gib+commit_reserve, reserve_system_gib)
        if message:
            return message
    if need > total/GIB:
        raise ValueError('模型预算加预留空间超过 GPU 总配额（含可用共享额度及系统预留），请调整配置')
    if need > free/GIB:
        host_note = f'，另为本次模型保留 {host_loading_gib:.1f} GiB CPU 内存' if host_loading_gib else ''
        return (f'等待内存：GPU 安全可用 {free/GIB:.1f} GiB，需要 {need:.1f} GiB（含 GPU 预留）；'
                f'系统保留 {reserve_system_gib:g} GiB{host_note}')
    return None


class Luid(c.Structure):
    _fields_ = [('low', c.c_uint32), ('high', c.c_int32)]


class AdapterDesc(c.Structure):
    _fields_ = [('description', c.c_wchar*128), ('vendor', c.c_uint32),
                ('device', c.c_uint32), ('subsystem', c.c_uint32), ('revision', c.c_uint32),
                ('dedicated', c.c_size_t), ('dedicated_system', c.c_size_t),
                ('shared', c.c_size_t), ('luid', Luid), ('flags', c.c_uint32)]


class VideoInfo(c.Structure):
    _fields_ = [(n, c.c_uint64) for n in ('budget', 'usage', 'available_reservation', 'reservation')]


def guid(value):
    return (c.c_ubyte*16).from_buffer_copy(uuid.UUID(value).bytes_le)


def method(obj, slot, restype, *argtypes):
    address = c.cast(obj, c.POINTER(c.POINTER(c.c_void_p))).contents[slot]
    return c.WINFUNCTYPE(restype, c.c_void_p, *argtypes)(address)


def checked(code):
    if code != 0:
        raise OSError(f'Windows GPU memory API: 0x{code & 0xffffffff:08x}')


class WindowsGpuMemory:
    def __init__(self):
        self.query = c.c_void_p()
        self.pdh = c.WinDLL('pdh.dll')
        self.pdh.PdhOpenQueryW.argtypes = [c.c_wchar_p, c.c_size_t, c.POINTER(c.c_void_p)]
        self.pdh.PdhAddEnglishCounterW.argtypes = [c.c_void_p, c.c_wchar_p, c.c_size_t, c.POINTER(c.c_void_p)]
        self.pdh.PdhCollectQueryData.argtypes = [c.c_void_p]
        self.pdh.PdhGetFormattedCounterArrayW.argtypes = [c.c_void_p, c.c_uint32, c.POINTER(c.c_uint32), c.POINTER(c.c_uint32), c.c_void_p]
        self.pdh.PdhCloseQuery.argtypes = [c.c_void_p]
        checked(self.pdh.PdhOpenQueryW(None, 0, c.byref(self.query)))
        self.counters = {}
        try:
            for key, name in [('shared', 'Shared Usage'), ('dedicated', 'Dedicated Usage')]:
                counter = c.c_void_p()
                checked(self.pdh.PdhAddEnglishCounterW(self.query, rf'\GPU Adapter Memory(*)\{name}', 0, c.byref(counter)))
                self.counters[key] = counter
        except Exception:
            self.close()
            raise

    def close(self):
        if self.query.value:
            self.pdh.PdhCloseQuery(self.query)
            self.query = c.c_void_p()

    def usage(self):
        class Value(c.Structure):
            _fields_ = [('status', c.c_uint32), ('value', c.c_int64)]
        class Item(c.Structure):
            _fields_ = [('name', c.c_wchar_p), ('value', Value)]
        checked(self.pdh.PdhCollectQueryData(self.query))
        result = {}
        for key, counter in self.counters.items():
            size, count = c.c_uint32(), c.c_uint32()
            status = self.pdh.PdhGetFormattedCounterArrayW(counter, 0x400, c.byref(size), c.byref(count), None)
            if status & 0xffffffff != 0x800007d2:  # PDH_MORE_DATA
                checked(status)
            buf = c.create_string_buffer(size.value)
            checked(self.pdh.PdhGetFormattedCounterArrayW(counter, 0x400, c.byref(size), c.byref(count), buf))
            for item in c.cast(buf, c.POINTER(Item))[:count.value]:
                if item.value.status in (0, 1) and item.value.value >= 0:
                    result.setdefault(item.name.lower(), {})[key] = item.value.value
        return result

    def read(self):
        cuda = c.WinDLL('nvcuda.dll')
        checked(cuda.cuInit(0))
        count = c.c_int()
        checked(cuda.cuDeviceGetCount(c.byref(count)))
        # Never infer ordinal correspondence for multiple GPUs.
        if count.value != 1:
            return None
        device, integrated = c.c_int(), c.c_int()
        checked(cuda.cuDeviceGet(c.byref(device), 0))
        checked(cuda.cuDeviceGetAttribute(c.byref(integrated), 18, device))
        if not integrated.value:
            return None
        luid, mask = Luid(), c.c_uint()
        checked(cuda.cuDeviceGetLuid(c.byref(luid), c.byref(mask), device))
        if mask.value != 1:
            raise OSError('多节点 GPU 暂不合并共享预算')
        factory = c.c_void_p()
        dxgi = c.WinDLL('dxgi.dll')
        create = dxgi.CreateDXGIFactory1
        create.argtypes = [c.c_void_p, c.POINTER(c.c_void_p)]
        checked(create(guid('770aae78-f26f-4dba-a829-253c83d1b387'), c.byref(factory)))
        try:
            for index in range(32):
                adapter = c.c_void_p()
                hr = method(factory, 12, c.c_long, c.c_uint, c.POINTER(c.c_void_p))(factory, index, c.byref(adapter))
                if hr & 0xffffffff == 0x887a0002:
                    break
                checked(hr)
                try:
                    desc = AdapterDesc()
                    checked(method(adapter, 10, c.c_long, c.POINTER(AdapterDesc))(adapter, c.byref(desc)))
                    if (desc.luid.low, desc.luid.high) != (luid.low, luid.high):
                        continue
                    adapter3 = c.c_void_p()
                    checked(method(adapter, 0, c.c_long, c.c_void_p, c.POINTER(c.c_void_p))(adapter, guid('645967a4-1392-4310-a798-8053ce3e93fd'), c.byref(adapter3)))
                    try:
                        info = VideoInfo()
                        checked(method(adapter3, 14, c.c_long, c.c_uint, c.c_uint, c.POINTER(VideoInfo))(adapter3, 0, 0, c.byref(info)))
                    finally:
                        method(adapter3, 2, c.c_ulong)(adapter3)
                    instance = f'luid_0x{luid.high & 0xffffffff:08x}_0x{luid.low:08x}_phys_0'
                    usage = self.usage().get(instance, {})
                    return {'is_uma': True, 'adapter_luid': instance,
                            'shared_total_bytes': desc.shared,
                            'shared_used_bytes': usage.get('shared'),
                            'dxgi_dedicated_used_bytes': usage.get('dedicated'),
                            'driver_budget_bytes': info.budget,
                            'memory_source': 'DXGI + Windows global GPU Adapter Memory counters'}
                finally:
                    method(adapter, 2, c.c_ulong)(adapter)
        finally:
            method(factory, 2, c.c_ulong)(factory)
        raise OSError('CUDA LUID 未匹配到 DXGI 适配器')
