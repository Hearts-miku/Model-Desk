"""Model Desk launch profile: local files, local API, no model downloads."""
from pathlib import Path
import json
import runpy
import sys


def prefer_desktop():
    """Set only this process's WDDM scheduling class. Never raise an idle process."""
    if sys.platform != 'win32':
        return
    import ctypes as c
    try:
        api = c.WinDLL('gdi32.dll')
        handle = c.c_void_p(-1)
        def read():
            level = c.c_int()
            status = api.D3DKMTGetProcessSchedulingPriorityClass(handle, c.byref(level))
            if status:
                raise OSError(f'GPU query NTSTATUS {status & 0xffffffff:#x}')
            return level.value
        if read() == 2:
            status = api.D3DKMTSetProcessSchedulingPriorityClass(handle, 1)
            if status or read() != 1:
                raise OSError(f'GPU BelowNormal not verified, NTSTATUS {status & 0xffffffff:#x}')
            print('[Model Desk] GPU scheduling: BelowNormal', flush=True)
    except (AttributeError, OSError) as exc:
        print(f'[Model Desk] GPU priority unavailable: {exc}', file=sys.stderr)


def model_configs(root):
    primary = root/'configs/comfyui-model-paths.yaml'
    paths = [str(primary)]
    active_roots = runpy.run_path(str(root/'manager/model_roots.py'))['active_roots']
    libraries = active_roots(root)
    if not libraries:
        return paths
    import yaml
    template = yaml.safe_load(primary.read_text(encoding='utf-8-sig'))['model_desk']
    extra = {}
    for library in libraries:
        for base in (library, library/'shared'):
            mapping = {}
            for key, value in template.items():
                if key in ('base_path', 'is_default'):
                    continue
                folders = []
                for line in value.splitlines():
                    relative = Path(line.strip())
                    if relative.parts[:1] != ('shared',) or '..' in relative.parts:
                        continue
                    folder = base/relative.relative_to('shared')
                    if folder.is_dir() and folder.resolve() == folder:
                        folders.append(str(folder))
                if folders:
                    mapping[key] = '\n'.join(folders)
            if mapping:
                extra['model_desk_' + str(len(extra))] = mapping
    if extra:
        # JSON is a YAML subset. Keep the user's primary mapping untouched.
        generated = root/'data/comfyui/model-desk-extra-paths.json'
        generated.parent.mkdir(parents=True, exist_ok=True)
        generated.write_text(json.dumps(extra, ensure_ascii=False), encoding='utf-8')
        paths.append(str(generated))
    return paths

if __name__ == '__main__':
    prefer_desktop()
    root = Path(__file__).resolve().parents[3]
    app = Path(__file__).resolve().parent / 'app'
    for name in ('custom_nodes','models','input','output','temp','user'):
        (root/'data/comfyui'/name).mkdir(parents=True, exist_ok=True)
    sys.path.insert(0, str(app))
    sys.argv = [str(app/'main.py'), '--listen', '127.0.0.1', '--port', '8188',
                '--base-directory', str(root/'data/comfyui'),
                '--extra-model-paths-config', *model_configs(root),
                '--disable-auto-launch', '--offline', '--reserve-vram', '8',
                '--disable-product-tips']
    runpy.run_path(str(app/'main.py'), run_name='__main__')
