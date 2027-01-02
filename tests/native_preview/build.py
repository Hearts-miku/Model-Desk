"""Build the local ARM64 native preview from the verified portable ZIP, from repo root."""
from pathlib import Path
import hashlib
import subprocess
import zipfile

out = Path('data/native-preview')
out.mkdir(parents=True, exist_ok=True)
base = Path('data/release0101/Model-Desk-0.10.1-windows-arm64.zip')
assert hashlib.sha256(base.read_bytes()).hexdigest() == '7cae0fb54a4ff7e026b88d68debf238caaef3a9b735e786207a818829068d7d0'
exe = out/'Model Desk.exe'
subprocess.run(['pwsh.exe','-NoProfile','-ExecutionPolicy','Bypass','-File',
                'manager/desktop/build.ps1','-OutputPath',str(exe)],check=True)
package = out/'Model-Desk-Standard-preview-arm64.zip'
engine = Path('tools/backends/llama.cpp/windows-b12973')
adapter = engine.parent/'windows-adapter/native_model.py'
with zipfile.ZipFile(base) as old, zipfile.ZipFile('tools/desktop-build/payload.zip') as payload, zipfile.ZipFile(package,'w',zipfile.ZIP_DEFLATED) as z:
    for name in old.namelist():
        if name not in payload.namelist() and name not in [exe.name,adapter.as_posix(),'START-HERE.txt']:
            z.writestr(name,old.read(name))
    for name in payload.namelist():
        z.writestr(name,payload.read(name))
    z.write(exe,exe.name)
    z.write(adapter)
    for f in engine.iterdir():
        if f.name in ('llama-server.exe','llama-server-impl.dll','LICENSE-LLVM-OpenMP') or (f.suffix=='.dll' and not f.name.endswith('-impl.dll')):
            z.write(f)
    z.writestr('configs/native-gguf.enabled','1')
    z.write('docs/native-preview.md','START-HERE.txt')
with zipfile.ZipFile(package) as z:
    assert z.testzip() is None
print(package,package.stat().st_size,hashlib.sha256(package.read_bytes()).hexdigest())

