"""Build native ARM64 dependency wheels using the workspace-local compiler."""
from pathlib import Path
import os
import subprocess
import sys
import shutil

ROOT = Path(__file__).resolve().parents[1]


def compiler_environment():
    env = dict(os.environ)
    vc = ROOT / 'tools/msvc/VC/Tools/MSVC/14.44.35207'
    sdk = ROOT / 'tools/msvc/Windows Kits/10'
    sdkv = '10.0.26100.0'
    paths = [vc/'bin/Hostarm64/arm64', sdk/'bin'/sdkv/'arm64',
             ROOT/'tools/rust/bin', ROOT/'tools/strawberry/perl/bin',
             ROOT/'tools/backends/xinference/env/Scripts',
             ROOT/'tools/backends/xinference/env/Lib/site-packages/bin']
    env['PATH'] = ';'.join(map(str, paths)) + ';' + env['PATH']
    env['INCLUDE'] = ';'.join(map(str, [vc/'include']+[sdk/'Include'/sdkv/d for d in ['ucrt','shared','um','winrt','cppwinrt']]))
    env['LIB'] = ';'.join(map(str, [vc/'lib/arm64', sdk/'Lib'/sdkv/'ucrt/arm64', sdk/'Lib'/sdkv/'um/arm64']))
    env.update({'DISTUTILS_USE_SDK':'1', 'MSSdk':'1', 'VSCMD_ARG_HOST_ARCH':'arm64', 'VSCMD_ARG_TGT_ARCH':'arm64',
                'CARGO_HOME':str(ROOT/'cache/cargo'), 'CARGO_HTTP_TIMEOUT':'180', 'CARGO_HTTP_MULTIPLEXING':'false',
                'OPENSSL_DIR':str(ROOT/'tools/openssl'), 'OPENSSL_STATIC':'1', 'PYTHONUTF8':'1',
                'PYO3_PYTHON':str(ROOT/'tools/backends/xinference/env/python.exe'),
                'NO_PROXY':'*', 'LC_ALL':'C', 'LANG':'C', 'CL':'/FS'})
    return env


if __name__ == '__main__':
    kind = sys.argv[1]
    env = compiler_environment()
    python = str(ROOT/'tools/backends/xinference/env/python.exe')
    if kind == 'xoscar':
        commands = [[python,'setup.py','bdist_wheel','--dist-dir',str(ROOT/'cache/installers')]]
        cwd = ROOT/'tools/backends/build/xoscar-0.12.3'
    elif kind == 'openssl':
        cwd = ROOT/'tools/backends/build/openssl-3.5.9'
        commands = [['perl','Configure','VC-WIN64-ARM','no-shared','no-tests',
                     '--prefix='+str(ROOT/'tools/openssl'),'--openssldir='+str(ROOT/'tools/openssl/ssl')],
                    [str(ROOT/'tools/jom/jom.exe'),'/J','16'], ['nmake','/nologo','install_sw']]
    elif kind == 'cryptography':
        cwd = ROOT/'tools/backends/build/cryptography-50.0.2'
        commands = [[python,'-m','build','--wheel','--no-isolation','--outdir',str(ROOT/'cache/installers')]]
    else:
        raise ValueError(kind)
    for command in commands:
        command[0] = shutil.which(command[0], path=env['PATH']) or command[0]
        subprocess.run(command,cwd=cwd,env=env,check=True)
