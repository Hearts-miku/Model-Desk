"""Reproducible backend bootstrap. Downloads software only, never model weights."""
from pathlib import Path
import concurrent.futures
import subprocess
import platform
import gzip
import hashlib
import json
import os
import re
import shutil
import sys
import time
import urllib.request
from urllib.parse import urljoin,unquote,urlsplit
import zipfile

ROOT=Path(__file__).resolve().parent.parent
DOWNLOADS=ROOT/'cache'/'installers'
OPENER=urllib.request.build_opener()

def fetch(url):
    req=urllib.request.Request(url,headers={'Accept-Encoding':'gzip','User-Agent':'ModelDesk-Installer/0.3'})
    for attempt in range(4):
        try:
            with OPENER.open(req,timeout=45) as r:
                body=r.read()
                if r.headers.get('Content-Encoding')=='gzip':body=gzip.decompress(body)
                return body
        except Exception:
            if attempt==3:raise
            time.sleep(attempt+1)

def metadata(name,version=None):
    return json.loads(fetch('https://pypi.org/pypi/'+name+('/'+version if version else '')+'/json'))

def download(url,path,sha256=None):
    import msvcrt
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    with path.with_suffix(path.suffix+'.lock').open('a+b') as lock:
        deadline=time.monotonic()+1800
        while True:
            lock.seek(0)
            try:msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1);break
            except OSError:
                if time.monotonic()>deadline:raise TimeoutError('Download lock: '+str(path))
                time.sleep(.2)
        return _download(url,path,sha256)

def _download(url,path,sha256=None):
    if sha256:sha256=sha256.lower()
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    def digest(p):
        h=hashlib.sha256()
        with p.open('rb') as f:
            for block in iter(lambda:f.read(4*1024*1024),b''):h.update(block)
        return h.hexdigest()
    if path.exists() and sha256 and digest(path)==sha256:return path
    print('Downloading',path.name,flush=True)
    with OPENER.open(urllib.request.Request(url,method='HEAD'),timeout=30) as r:
        size=int(r.headers.get('Content-Length',0));ranges=r.headers.get('Accept-Ranges')=='bytes'
    if not ranges and size>2*1024*1024:
        with OPENER.open(urllib.request.Request(url,headers={'Range':'bytes=0-0'}),timeout=30) as r:
            ranges=r.status==206 and r.headers.get('Content-Range','').startswith('bytes 0-0/')
    temp=path.with_suffix(path.suffix+'.partial')
    if ranges and size>2*1024*1024:
        parts=path.with_suffix(path.suffix+'.parts');parts.mkdir(exist_ok=True)
        chunk=1024*1024
        def part(i):
            first=i*chunk;last=min(size,first+chunk)-1;p=parts/str(i)
            if p.exists() and p.stat().st_size==last-first+1:return p
            for attempt in range(5):
                try:
                    req=urllib.request.Request(url,headers={'Range':f'bytes={first}-{last}'})
                    with OPENER.open(req,timeout=40) as r:
                        if r.status!=206 or not r.headers.get('Content-Range','').startswith(f'bytes {first}-{last}/'):
                            raise ValueError('Server ignored byte range')
                        body=r.read()
                    if len(body)!=last-first+1:raise ValueError('Short download')
                    p.write_bytes(body);return p
                except Exception:
                    if attempt==4:raise
                    time.sleep(1+attempt)
        count=(size+chunk-1)//chunk;done=0;last_report=0
        with concurrent.futures.ThreadPoolExecutor(64 if 'pypi.nvidia.com' in url else 16) as pool:
            for f in concurrent.futures.as_completed([pool.submit(part,i) for i in range(count)]):
                f.result();done+=1
                if time.monotonic()-last_report>10 or done==count:
                    print(path.name,f'{done}/{count} MiB chunks',flush=True);last_report=time.monotonic()
        with temp.open('wb') as output:
            for i in range(count):
                with (parts/str(i)).open('rb') as input:shutil.copyfileobj(input,output)
        if sha256 and digest(temp)!=sha256:raise ValueError('Checksum mismatch: '+path.name)
        for i in range(count):(parts/str(i)).unlink()
        parts.rmdir()
    else:
        with OPENER.open(url,timeout=60) as r, temp.open('wb') as f:
            shutil.copyfileobj(r,f,1024*1024)
        if sha256 and digest(temp)!=sha256:raise ValueError('Checksum mismatch: '+path.name)
    temp.replace(path)
    print('Saved',path.name,path.stat().st_size,flush=True)
    return path

def bootstrap():
    DOWNLOADS.mkdir(parents=True,exist_ok=True)
    uv=metadata('uv','0.13.6')
    wheel=next(f for f in uv['urls'] if 'win_arm64' in f['filename'] and f['filename'].endswith('.whl'))
    path=download(wheel['url'],DOWNLOADS/wheel['filename'],wheel['digests']['sha256'])
    uvdir=ROOT/'tools'/'uv';uvdir.mkdir(parents=True,exist_ok=True)
    with zipfile.ZipFile(path) as z:
        for name in z.namelist():
            if name.endswith('/uv.exe'):(uvdir/'uv.exe').write_bytes(z.read(name))
            if name.endswith('/LICENSE-MIT') or name.endswith('/LICENSE-APACHE'):(uvdir/Path(name).name).write_bytes(z.read(name))
    for backend in ['xinference','comfyui']:
        env=ROOT/'tools'/'backends'/backend/'env'
        if not env.exists():shutil.copytree(ROOT/'tools'/'python',env,ignore=shutil.ignore_patterns('__pycache__'))
        site=env/'Lib'/'site-packages';site.mkdir(parents=True,exist_ok=True)
        (env/'python313._pth').write_text('python313.zip\n.\nLib/site-packages\n../app\nimport site\n',encoding='ascii')
    record={'uv_version':uv['info']['version'],'uv_wheel':wheel,'python':'3.13.9','architecture':'win_arm64'}
    (DOWNLOADS/'bootstrap.json').write_text(json.dumps(record,indent=2),encoding='utf-8')
    print('Bootstrap ready',uv['info']['version'],flush=True)

def vendor():
    records=[]
    for name,version in [('torch','2.14.0'),('torchvision','0.29.0'),('torchaudio','2.11.0')]:
        base='https://pypi.nvidia.com/nvtorch_oot/'+name+'/'
        links=re.findall(r'href="([^"]+)"',fetch(base).decode())
        link=next(x for x in links if unquote(x).startswith(name+'-'+version+'+cu134-cp313-cp313-win_arm64.whl'))
        url=urljoin(base,link.split('#')[0]);sha=link.split('#sha256=')[1]
        records.append({'url':url,'sha256':sha,'filename':unquote(urlsplit(url).path.rsplit('/',1)[-1])})
    DOWNLOADS.mkdir(parents=True,exist_ok=True)
    (DOWNLOADS/'nvidia-wheels.json').write_text(json.dumps(records,indent=2),encoding='utf-8')
    with concurrent.futures.ThreadPoolExecutor(3) as pool:
        futures=[pool.submit(download,r['url'],DOWNLOADS/r['filename'],r['sha256']) for r in records]
        for f in concurrent.futures.as_completed(futures):print('Vendor wheel ready:',f.result(),flush=True)

def comfy_source():
    version='v0.43.0'
    archive=download('https://codeload.github.com/Comfy-Org/ComfyUI/zip/refs/tags/'+version,DOWNLOADS/('ComfyUI-'+version+'.zip'))
    dest=ROOT/'tools'/'backends'/'comfyui'/'app';dest.mkdir(parents=True,exist_ok=True)
    with zipfile.ZipFile(archive) as z:
        for entry in z.infolist():
            parts=Path(entry.filename).parts[1:]
            if not parts or entry.is_dir():continue
            target=dest.joinpath(*parts)
            if not target.resolve().is_relative_to(dest.resolve()):raise ValueError('Archive path traversal')
            target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes(z.read(entry))
    print('ComfyUI source ready',version,flush=True)

def prefetch(names):
    def one(spec):
        name, _, version = spec.partition('==')
        m=metadata(name,version or None)
        candidates=[]
        for f in m['urls']:
            n=f['filename']
            if not n.endswith('.whl'):continue
            if n.endswith('none-any.whl'):
                candidates.append((2,f))
            elif n.endswith('win_arm64.whl'):
                py,abi,plat=n[:-4].rsplit('-',3)[-3:]
                if py=='cp313' and abi=='cp313':candidates.append((0,f))
                elif abi=='abi3' and re.fullmatch(r'cp3\d+',py) and int(py[2:])<=313:candidates.append((1,f))
                elif abi=='none':candidates.append((2,f))
        if not candidates:
            print('NO NATIVE WHEEL',name,m['info']['version'],flush=True);return
        f=sorted(candidates,key=lambda t:t[0])[0][1]
        return download(f['url'],DOWNLOADS/f['filename'],f['digests']['sha256'])
    errors=[]
    with concurrent.futures.ThreadPoolExecutor(4) as pool:
        futures={pool.submit(one,n):n for n in names}
        for f in concurrent.futures.as_completed(futures):
            try:print('Prefetch',f.result(),flush=True)
            except Exception as exc:
                errors.append(futures[f]);print('FAILED',futures[f],str(exc),flush=True)
    if errors:raise RuntimeError('Prefetch failed: '+','.join(errors))

UV = ROOT/'tools/uv/uv.exe'
XOSCAR = 'xoscar-0.12.3+modeldesk.arm64.2-cp313-cp313-win_arm64.whl'
KINDS = {'comfyui': '0.43.0', 'xinference': '4.1.0'}


def check_package():
    """Offline checks only. Do not touch live engines, models or credentials."""
    required = ['AGENTS.md', 'MODEL_INSTALLATION.md', 'skills/model-desk/SKILL.md',
                'manager/model_roots.py', 'configs/comfyui-model-paths.yaml', 'configs/cuda-arm64.html',
                'tools/python/python.exe', 'tools/lora-studio/setup_env.ps1',
                'tools/uv/uv.exe', 'tools/backends/build/apply_xinference_nvml.py']
    for kind in KINDS:
        required.extend([f'tools/backends/{kind}/launch.py', f'configs/{kind}-lock.txt'])
    missing = [name for name in required if not (ROOT/name).is_file()]
    if missing:
        raise FileNotFoundError('Extract the full portable release. Missing: ' + ', '.join(missing))
    if sys.platform != 'win32' or platform.machine().upper() != 'ARM64':
        raise RuntimeError('This release targets Windows ARM64')
    subprocess.run([str(UV), '--version'], check=True)
    print('Workspace:', ROOT)
    print('Free GiB:', round(shutil.disk_usage(ROOT).free / 2**30, 1))
    print('Portable files OK. Backend dependencies and GPU not tested.')


def setup(kind):
    """Install one optional environment in a fresh workspace only."""
    if kind not in KINDS:
        raise ValueError('Choose comfyui or xinference')
    check_package()
    folder = ROOT/'tools/backends'/kind
    env = folder/'env'
    marker = env/'.modeldesk-incomplete'
    config = ROOT/'configs/backends.json'
    def settings():
        return json.loads(config.read_text(encoding='utf-8-sig')) if config.exists() else {}
    if settings().get(kind, {}).get('ready') or (env.exists() and not marker.is_file()):
        raise RuntimeError('Existing backend detected. Use a new workspace.')
    DOWNLOADS.mkdir(parents=True, exist_ok=True)
    if kind == 'xinference':
        wheel = ROOT/'tools/installation-assets'/XOSCAR
        if not wheel.is_file() or hashlib.sha256(wheel.read_bytes()).hexdigest() != '3916834f6b304b734b149d44c388d7b4bfbd1e5a9bb99d5cf09547e44a254440':
            raise RuntimeError('Missing or invalid Xoscar wheel. Use the portable release.')
    if not env.exists():
        env.mkdir()
        marker.touch()
    for src in (ROOT/'tools/python').iterdir():
        if src.is_file():
            shutil.copy2(src,env/src.name)
    (env/'Lib/site-packages').mkdir(parents=True,exist_ok=True)
    (env/'python313._pth').write_text('python313.zip\n.\nLib/site-packages\n../app\nimport site\n',encoding='ascii')
    python = str(env/'python.exe')
    cmd = [str(UV),'pip','install','--python',python,'--no-python-downloads',
           '--only-binary',':all:','--no-deps','--cache-dir',str(ROOT/'cache/uv'),
           '--find-links',str(DOWNLOADS),'--index-url','https://pypi.org/simple',
           '--find-links',str(ROOT/'configs/cuda-arm64.html'),
           '-r',str(ROOT/f'configs/{kind}-lock.txt')]
    if kind == 'xinference':
        cmd.extend(str(w) for w in sorted(wheel.parent.glob('*.whl')) if w.name in {XOSCAR, 'cryptography-50.0.2-cp313-abi3-win_arm64.whl', 'setproctitle-1.3.8-cp313-cp313-win_arm64.whl', 'quantile_python-1.1-py3-none-any.whl'})
    options = os.environ.copy()
    options.setdefault('UV_CONCURRENT_DOWNLOADS', '5')
    subprocess.run(cmd, check=True, env=options)
    if kind == 'comfyui' and not (folder/'app/main.py').is_file():
        if (folder/'app').exists():
            raise RuntimeError('Incomplete ComfyUI app directory. Inspect before retrying.')
        comfy_source()
    if kind == 'xinference':
        subprocess.run([sys.executable,str(ROOT/'tools/backends/build/apply_xinference_nvml.py')],check=True)
    probe = 'import torch, torchvision; '
    probe += 'from xinference.deploy.cmdline import local; import xoscar' if kind == 'xinference' else 'import yaml, folder_paths, comfy.model_management'
    subprocess.run([python,'-c',probe],check=True,cwd=folder)
    subprocess.run([python,'-c','import torch; torch.zeros(1,device="cuda")'],check=True)
    from core import atomic_json
    record = settings()
    record[kind] = dict(ready=True,version=KINDS[kind],architecture='win_arm64')
    atomic_json(config,record)
    marker.unlink()
    print(kind, 'dependencies installed. Start from Model Desk and verify the local API.')


if __name__=='__main__':
    if sys.argv[1:] == ['check']:check_package()
    elif len(sys.argv)==3 and sys.argv[1]=='setup':setup(sys.argv[2])
    elif sys.argv[1:] == ['bootstrap']:bootstrap()
    elif sys.argv[1:] == ['vendor']:vendor()
    elif sys.argv[1:] == ['comfy']:comfy_source()
    elif sys.argv[1:2] == ['prefetch']:prefetch(sys.argv[2:])
    else:
        for name in sys.argv[1:]:
            m=metadata(name)
            print(json.dumps({'name':name,'version':m['info']['version'],'requires':m['info']['requires_dist'],'wheels':[{'file':f['filename'],'size':f['size']} for f in m['urls'] if 'win_arm64' in f['filename'] or 'none-any' in f['filename']]},ensure_ascii=False),flush=True)
