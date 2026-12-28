"""Skip the non-CUDA NVIDIA NPU in Xinference 4.1.0's two NVML samplers.

Run with tools/python/python.exe after reinstalling the Windows backend.
Native llama.cpp shares this site-packages directory with Xinference.
"""
from pathlib import Path
import shutil


ROOT = Path(__file__).resolve().parents[3]
SITE = ROOT / "tools/backends/xinference/env/Lib/site-packages"
TARGET = SITE / "xinference/device_utils.py"
BACKUP = ROOT / "data/backups/xinference-4.1.0-before-npu-filter/device_utils.py"


def patch(source):
    # Keep NVML indices intact, including when CUDA_VISIBLE_DEVICES reorders GPUs.
    changes = [
        ('def _get_info_by_pynvml(gpu_id: int) -> Dict[str, float]:',
         '''def _is_nvidia_npu(name):
    # Model Desk: Windows NVML also enumerates the NPU on RTX Spark N1X.
    return name in ("NVIDIA NPU", b"NVIDIA NPU")


def _get_info_by_pynvml(gpu_id: int) -> Dict[str, float]:'''),
        ('    gpu_name = nvmlDeviceGetName(handler)',
         '''    gpu_name = nvmlDeviceGetName(handler)
    if _is_nvidia_npu(gpu_name):
        return {}'''),
        ('''        return _collect_gpu_info_with_env(
            "CUDA_VISIBLE_DEVICES",
            nvmlDeviceGetCount,''',
         '''        devices = _collect_gpu_info_with_env(
            "CUDA_VISIBLE_DEVICES",
            nvmlDeviceGetCount,'''),
        ('''            shutdown_fn=nvmlShutdown,
        )''',
         '''            shutdown_fn=nvmlShutdown,
        )
        return {key: info for key, info in devices.items() if info}'''),
        ('''            nvmlDeviceGetHandleByIndex,
            nvmlInit,''',
         '''            nvmlDeviceGetHandleByIndex,
            nvmlDeviceGetName,
            nvmlInit,'''),
        ('                processes = nvmlDeviceGetComputeRunningProcesses(handle)',
         '''                if _is_nvidia_npu(nvmlDeviceGetName(handle)):
                    continue
                processes = nvmlDeviceGetComputeRunningProcesses(handle)'''),
    ]
    for old, new in changes:
        if source.count(new) == 1:
            continue
        if source.count(old) != 1:
            raise RuntimeError(f"Unexpected Xinference source near {old!r}")
        source = source.replace(old, new)
    return source


def main():
    if not (SITE / "xinference-4.1.0.dist-info/METADATA").is_file():
        raise RuntimeError("Review the NVML patch for this Xinference version")
    original = TARGET.read_bytes()
    source = original.decode("utf-8").replace("\r\n", "\n")
    updated = patch(source)
    compile(updated, str(TARGET), "exec")
    if updated == source:
        print("NVML filter already installed")
        return
    BACKUP.parent.mkdir(parents=True, exist_ok=True)
    if not BACKUP.exists():
        shutil.copy2(TARGET, BACKUP)
    if BACKUP.read_bytes() != original:
        raise RuntimeError("Existing backup differs from the installed source")
    temp = TARGET.with_suffix(".py.new")
    with temp.open("x", encoding="utf-8", newline="\r\n" if b"\r\n" in original else "\n") as f:
        f.write(updated)
    temp.replace(TARGET)
    print(f"Patched {TARGET}\nBackup: {BACKUP}")


if __name__ == "__main__":
    main()
