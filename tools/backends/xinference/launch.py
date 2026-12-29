"""Native ARM64 single-machine Xinference profile."""
import os
from pathlib import Path
os.environ.setdefault('TRITON_CACHE_DIR', str(Path(__file__).resolve().parents[3]/'cache/triton'))
os.environ['HF_DEACTIVATE_ASYNC_LOAD'] = '0'
if __name__ == '__main__':
    # Share actor authentication with the isolated WSL worker; API credentials stay unchanged.
    _actor_key_path = Path(__file__).resolve().parents[3]/'configs/private/xoscar.key'
    if not _actor_key_path.exists():
        import secrets
        _actor_key_path.parent.mkdir(parents=True, exist_ok=True)
        with _actor_key_path.open('x', encoding='ascii') as _key_file:
            _key_file.write(secrets.token_hex(32))
    os.environ['XOSCAR_AUTH_KEY'] = _actor_key_path.read_text(encoding='ascii').strip()

    # Initialize the native crypto extension before actor threads start.
    from cryptography.hazmat.bindings import _rust
    import multiprocessing
    multiprocessing.freeze_support()
    from xinference.deploy.cmdline import local
    import xinference.deploy.local as local_deploy
    # A fixed loopback actor port avoids mirrored-network ephemeral-port races.
    local_deploy.get_next_port = lambda: 19977
    # Imported dependencies can already select Windows' spawn context.
    # Xinference 4.1.0 selects it again; an identical selection is harmless.
    original_set_start_method = multiprocessing.set_start_method
    def set_start_method(method, force=False):
        if method == 'spawn' and not force and multiprocessing.get_start_method(allow_none=True) == 'spawn':
            return
        return original_set_start_method(method, force=force)
    multiprocessing.set_start_method = set_start_method
    local(args=['--host', '127.0.0.1', '--port', '9997',
                '--metrics-exporter-host', '127.0.0.1', '--metrics-exporter-port', '9996'])
