"""Run from a checkout with python tests/check_portable.py path/to/portable.zip."""
import hashlib
from pathlib import Path
import sys
import zipfile


def check(archive):
    root = Path(__file__).resolve().parents[1]
    files = [
        'AGENTS.md', 'MODEL_INSTALLATION.md', 'configs/comfyui-model-paths.yaml',
        'configs/cuda-arm64.html', 'configs/comfyui-lock.txt', 'configs/xinference-lock.txt',
        'manager/model_roots.py', 'manager/install_backends.py', 'manager/core.py',
        'manager/model_suites.py', 'tools/backends/comfyui/launch.py',
        'tools/backends/xinference/launch.py', 'tools/lora-studio/setup_env.ps1',
        'skills/model-desk/SKILL.md', 'skills/model-desk/references/quick-install.md',
    ]
    with zipfile.ZipFile(archive) as package:
        names = package.namelist()
        assert len(names) == len(set(names)) and package.testzip() is None
        for name in names:
            assert not name.startswith(('data/', 'cache/', 'configs/private/', 'xinference/')), name
            assert name not in ('configs/manager.json', 'configs/backends.json'), name
            assert not name.startswith('shared/') or name.endswith('/'), name
        for name in files:
            assert package.read(name).replace(b'\r\n', b'\n') == (root/name).read_bytes().replace(b'\r\n', b'\n'), name
        for name in ['Model Desk.exe', 'tools/python/python.exe', 'tools/uv/uv.exe',
                     'tools/uv/LICENSE-MIT', 'tools/uv/LICENSE-APACHE']:
            assert package.getinfo(name).file_size > 0, name
        for prefix in ('xoscar-', 'cryptography-', 'quantile_python-', 'setproctitle-'):
            assert any(n.startswith('tools/installation-assets/' + prefix) and n.endswith('.whl')
                       for n in names), prefix
    print(archive.name, hashlib.sha256(archive.read_bytes()).hexdigest())


if __name__ == '__main__':
    check(Path(sys.argv[1]))
