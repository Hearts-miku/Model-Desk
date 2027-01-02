"""Single-model, loopback-only llama.cpp service for the standard portable build."""
import runpy
import threading
from types import SimpleNamespace

import adapters
from llamacpp_backend import loading_reserves

ENDPOINT = 'http://127.0.0.1:18083'


class NativeServer:
    def __init__(self, root):
        self.root = root
        self.enabled = (root/'configs/native-gguf.enabled').is_file()
        self.lock = threading.RLock()
        self.instance = None

    def selected(self, profile):
        return self.enabled and profile.get('parameters', {}).get('model_engine') == 'llama.cpp'

    def current(self):
        if self.instance is None:
            return None
        with self.lock:
            obj = self.instance
            if obj and obj._native_proc.poll() is not None:
                self.stop(obj.model_uid)
                return None
            return obj

    def stop(self, uid):
        with self.lock:
            if not self.instance or self.instance.model_uid != uid:
                raise ValueError('No matching native model')
            self.adapter['stop'](self.instance)
            self.instance = None
            return {'stopped': True}

    def start(self, profile, path, reserve):
        with self.lock:
            if self.current():
                raise ValueError('Stop the running native GGUF model first')
            base = self.root/'tools/backends/llama.cpp'
            exe = base/'windows-b12973/llama-server.exe'
            if not exe.is_file():
                raise FileNotFoundError(exe)
            self.adapter = runpy.run_path(str(base/'windows-adapter/native_model.py'),
                                          init_globals={'DIRECT_EXE': exe})
            cfg = adapters.launch_payload(profile, path, root=self.root)
            physical, commit = loading_reserves(reserve)
            estimate = profile['memory_estimate']
            cfg['modeldesk_loading_memory'] = dict(
                physical_gib=physical + estimate['host_loading_gib'],
                commit_gib=commit + estimate['commit_gib'])
            family = SimpleNamespace(model_name=cfg['model_name'], model_ability=[], context_length=None)
            obj = SimpleNamespace(model_uid=profile['uid'], model_path=path,
                                  _llamacpp_model_config=cfg, model_family=family,
                                  quantization=cfg['quantization'], direct_port=18083)
            (self.root/'configs/private').mkdir(parents=True, exist_ok=True)
            self.adapter['load'](obj)
            try:
                models = self.adapter['request'](obj, '/v1/models')['data']
                if not any(m['id'] == obj.model_uid for m in models):
                    raise RuntimeError('Native model alias mismatch')
            except BaseException:
                self.adapter['stop'](obj)
                raise
            self.instance = obj
            return dict(endpoint=ENDPOINT, uid=obj.model_uid, verified_in_model_list=True)
