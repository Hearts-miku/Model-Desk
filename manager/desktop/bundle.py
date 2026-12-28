"""Build embedded payload from source and the signed portable ARM64 Python."""
from pathlib import Path
import hashlib
import zipfile

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / 'tools' / 'desktop-build'
OUT.mkdir(parents=True, exist_ok=True)
payload = OUT / 'payload.zip'
files = []
for p in (ROOT/'tools'/'python').iterdir():
    if p.is_file() and p.suffix.lower() not in {'.pyc', '.log'}:
        files.append(p)
for p in (ROOT/'manager').glob('*.py'):
    files.append(p)
files.extend(p for p in (ROOT/'manager'/'web').iterdir() if p.is_file())
with zipfile.ZipFile(payload, 'w', zipfile.ZIP_DEFLATED, compresslevel=6) as z:
    for p in sorted(files):
        info=zipfile.ZipInfo(p.relative_to(ROOT).as_posix(), date_time=(2026,1,1,0,0,0))
        info.compress_type=zipfile.ZIP_DEFLATED
        z.writestr(info,p.read_bytes())
digest=hashlib.sha256(payload.read_bytes()).hexdigest()
(OUT/'PayloadInfo.cs').write_text('namespace ModelDesk { internal static class PayloadInfo { public const string Version = "v0.10.0-'+digest[:16]+'"; } }',encoding='utf-8')
print('Payload:',payload.stat().st_size,'bytes',digest)
