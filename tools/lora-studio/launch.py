import os, sys, subprocess, json, time, socket, urllib.request, urllib.error, webbrowser, pathlib

WORKSPACE = os.getenv('LORA_STUDIO_WORKSPACE')
if not WORKSPACE:
    sys.stderr.write('LORA_STUDIO_WORKSPACE not set\n')
    sys.exit(1)
workspace = pathlib.Path(WORKSPACE).resolve()
port = 8766
log_dir = workspace / 'data' / 'lora-studio'
log_dir.mkdir(parents=True, exist_ok=True)
log_path = log_dir / 'launch.log'

def is_port_in_use():
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        s.settimeout(0.5)
        s.connect(('127.0.0.1', port))
        return True
    except Exception:
        return False
    finally:
        s.close()

def health_check():
    try:
        with urllib.request.urlopen(f'http://127.0.0.1:{port}/health', timeout=2) as resp:
            data = json.load(resp)
            if data.get('service') == 'lora-studio' and data.get('workspace') == str(workspace):
                return True
    except Exception:
        return False
    return False

def start_server():
    python_exe = workspace / 'tools' / 'python' / 'python.exe'
    server_py = pathlib.Path(__file__).resolve().parent / 'server.py'
    # Ensure hidden window on Windows
    CREATE_NO_WINDOW = 0x08000000
    with open(log_path, 'a', encoding='utf-8') as log_file:
        proc = subprocess.Popen([str(python_exe), str(server_py)], cwd=str(workspace),
                                stdout=log_file, stderr=subprocess.STDOUT,
                                creationflags=CREATE_NO_WINDOW)
    return proc

def ensure():
    if health_check():
        return f'http://127.0.0.1:{port}'
    if is_port_in_use():
        raise RuntimeError(f'Port {port} is occupied by another service')
    start_server()
    deadline = time.time() + 15
    while time.time() < deadline:
        if health_check():
            return f'http://127.0.0.1:{port}'
        time.sleep(0.5)
    raise RuntimeError('LoRA Studio failed to start, see log at ' + str(log_path))

def status():
    return {'running': health_check(), 'log': str(log_path)}

def open_browser():
    url = ensure()
    webbrowser.open(url)

if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser(description='LoRA Studio launcher')
    parser.add_argument('--ensure', action='store_true', help='ensure server is running and output URL')
    parser.add_argument('--open', action='store_true', help='ensure server and open browser')
    parser.add_argument('--status', action='store_true', help='report running status')
    args = parser.parse_args()
    if args.ensure:
        print(json.dumps({'url': ensure()}))
    elif args.open:
        open_browser()
    elif args.status:
        print(json.dumps(status()))
    else:
        parser.print_help()
