"""Version-scoped WSL vLLM lazy shard cache-release patch."""
from pathlib import Path
import importlib.metadata
import importlib.util
import py_compile

OLD = '        else:\n            with safe_open(st_file, framework="pt") as f:\n                for name in f.keys():  # noqa: SIM118\n                    if should_skip_weight(name, local_expert_ids):\n                        continue\n                    param = f.get_tensor(name)\n                    yield name, param\n'
NEW = OLD + '                    del param\n            # MODELDESK_LAZY_SHARD_RELEASE_V1: wait before dropping source pages.\n            if safetensors_load_strategy == "lazy":\n                import gc\n                import os\n                if torch.cuda.is_initialized():\n                    torch.cuda.synchronize()\n                del f\n                gc.collect()\n                with open(st_file, "rb") as cache_file:\n                    os.posix_fadvise(cache_file.fileno(), 0, 0, os.POSIX_FADV_DONTNEED)\n                logger.info("ModelDesk released lazy shard file cache: %s", st_file)\n'

MEM_OLD = "        if current_platform.is_integrated_gpu(device.index):\n            # On UMA"
MEM_NEW = "        # MODELDESK_WSL_CUDA_BUDGET_V1: guest RAM is not the WDDM GPU pool.\n        import platform\n        if current_platform.is_integrated_gpu(device.index) and 'microsoft' not in platform.release().lower():\n            # On UMA"

def replace_checked(target, old, new, suffix):
    source = target.read_text()
    if new in source: return
    if source.count(old) != 1: raise RuntimeError('Unexpected vLLM source; refusing patch: '+str(target))
    backup = target.with_suffix(suffix)
    if not backup.exists(): backup.write_bytes(target.read_bytes())
    changed=source.replace(old,new,1)
    compile(changed,str(target),'exec')
    target.write_text(changed)
    py_compile.compile(str(target),doraise=True)

def apply():
    if importlib.metadata.version('vllm') != '0.32.0':
        raise RuntimeError('Review ModelDesk patches for this vLLM version')
    root=Path(importlib.util.find_spec('vllm').origin).parent
    replace_checked(root/'model_executor/model_loader/weight_utils.py',OLD,NEW,'.py.modeldesk-before-shard-release')
    replace_checked(root/'utils/mem_utils.py',MEM_OLD,MEM_NEW,'.py.modeldesk-before-wsl-budget')
    return 'vLLM 0.32.0: shard release and WSL CUDA budget verified'

if __name__ == '__main__': print(apply())
