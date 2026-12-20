"""Use kernel start ticks for local actor identity in the dedicated WSL worker."""
import hashlib
import importlib.metadata
import sys
from pathlib import Path

base = Path("/opt/xinference-worker-env/lib/python3.12/site-packages/xoscar/backends/indigen")
assert sys.prefix == "/opt/xinference-worker-env" and importlib.metadata.version("xoscar") == "0.12.3"
helper = '''def _start_ticks(pid):
    # /proc field 22 is relative to boot and survives WSL wall-clock adjustments.
    try:
        with open(f"/proc/{pid}/stat", "rb") as stat:
            return int(stat.read().rsplit(b") ", 1)[1].split()[19])
    except FileNotFoundError:
        raise psutil.NoSuchProcess(pid) from None


'''
changes = {
    "handoff.py": ("bda71ab27d746149070451c89acb0913721a42abfe066be8847f334b811260b9", [
        ("def _identity()", helper + "def _identity()"),
        ("psutil.Process().create_time()", "_start_ticks(os.getpid())"),
        ("psutil.Process(popen.pid).create_time()", "_start_ticks(popen.pid)"),
        ("process.create_time()", "_start_ticks(process.pid)"),
    ]),
    "pool.py": ("e09f3b60f296e9ee31ebaa65f6ec0d747b867449cdcb727df27a49c8aa1da516", [
        ("from .handoff import (", "from .handoff import (\n    _start_ticks,"),
        ("p.create_time() != process.identity", "_start_ticks(p.pid) != process.identity"),
    ]),
}
pending = []
for name, (digest, substitutions) in changes.items():
    path = base / name
    backup = path.with_suffix(".py.before-modeldesk-start-ticks")
    original = (backup if backup.exists() else path).read_bytes()
    if hashlib.sha256(original).hexdigest() != digest:
        raise RuntimeError(f"Unrecognized upstream {name}")
    updated = original.decode()
    for old, new in substitutions:
        assert old in updated
        updated = updated.replace(old, new)
    compile(updated, name, "exec")
    if path.read_bytes() not in (original, updated.encode()):
        raise RuntimeError(f"Unexpected changes in {path}")
    pending.append((path, backup, original, updated.encode()))
for path, backup, original, updated in pending:
    if not backup.exists():
        backup.write_bytes(original)
    if path.read_bytes() != updated:
        tmp = path.with_suffix(".py.modeldesk-tmp")
        tmp.write_bytes(updated)
        tmp.replace(path)
print("xoscar 0.12.3 WSL process identity verified")
