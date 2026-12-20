import os
import sys
import json
import threading
import time
import unittest
from http.server import HTTPServer
from urllib import request
from urllib.error import HTTPError
from pathlib import Path

# Ensure package path
sys.path.append(str(Path(__file__).resolve().parent.parent))
import server
import jobs

class FakeProcess:
    def __init__(self, returncode=0, poll_side_effect=None):
        self.returncode = returncode
        self._poll_vals = poll_side_effect or []
        self._idx = 0
    def poll(self):
        if self._idx < len(self._poll_vals):
            val = self._poll_vals[self._idx]
            self._idx += 1
            return val
        return self.returncode
    def wait(self, timeout=None):
        return self.returncode
    def terminate(self):
        pass
    def kill(self):
        pass

class HttpServerTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # temporary workspace
        cls.temp_dir = Path('temp_http_ws')
        if cls.temp_dir.exists():
            import shutil; shutil.rmtree(cls.temp_dir)
        cls.temp_dir.mkdir(parents=True)
        os.environ['LORA_STUDIO_WORKSPACE'] = str(cls.temp_dir)
        # create minimal model dir to satisfy /models (even though not used)
        (cls.temp_dir / 'shared' / 'llm' / 'dummy').mkdir(parents=True, exist_ok=True)
        (cls.temp_dir / 'shared' / 'llm' / 'dummy' / 'config.json').write_text('{"architectures": ["LlamaForCausalLM"]}', encoding='utf-8')
        (cls.temp_dir / 'shared' / 'llm' / 'dummy' / 'tokenizer.json').write_text('{}', encoding='utf-8')
        (cls.temp_dir / 'shared' / 'llm' / 'dummy' / 'model.safetensors').write_text('', encoding='utf-8')
        # Patch Popen to avoid real training
        cls.patcher = unittest.mock.patch('jobs.subprocess.Popen', return_value=FakeProcess())
        cls.patcher.start()
        # start server on a free port
        cls.port = 8767
        os.environ['LORA_STUDIO_PORT'] = str(cls.port)
        server.LoRAHandler.static_dir = Path(__file__).resolve().parents[2] / 'tools' / 'lora-studio' / 'static'
        cls.httpd = HTTPServer(('127.0.0.1', cls.port), server.LoRAHandler)
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()
        # give server a moment to start
        time.sleep(0.5)
        cls.base_url = f'http://127.0.0.1:{cls.port}'
        # fetch token for later use
        resp = request.urlopen(f'{cls.base_url}/token')
        cls.token = json.loads(resp.read().decode())['token']

    def test_acceleration_catalog_and_rejection(self):
        with request.urlopen(self.base_url + '/accelerators') as response:
            profiles = json.load(response)
        self.assertEqual([p['id'] for p in profiles], ['none', 'qwen_fla'])
        req = request.Request(self.base_url + '/acceleration/check',
                              data=json.dumps({'model_path': 'model', 'train_file': 'data', 'acceleration': 'bad'}).encode(),
                              headers={'Authorization': 'Bearer ' + self.token})
        with request.urlopen(req) as response:
            self.assertFalse(json.load(response)['ready'])

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.thread.join(timeout=2)
        cls.patcher.stop()
        import shutil; shutil.rmtree(cls.temp_dir, ignore_errors=True)

    def _request(self, method, path, data=None, headers=None):
        url = f'{self.base_url}{path}'
        hdrs = {'Authorization': f'Bearer {self.token}'}
        if headers:
            hdrs.update(headers)
        if data is not None:
            data_bytes = json.dumps(data).encode('utf-8')
            hdrs['Content-Type'] = 'application/json'
        else:
            data_bytes = None
        req = request.Request(url, data=data_bytes, headers=hdrs, method=method)
        return request.urlopen(req)

    def test_bad_host_token(self):
        # Host header not matching 127.0.0.1
        req = request.Request(f'{self.base_url}/token', headers={'Host': f'evil.example:{self.port}', 'Authorization': f'Bearer {self.token}'})
        with self.assertRaises(HTTPError) as cm:
            request.urlopen(req)
        self.assertEqual(cm.exception.code, 403)

    def test_path_traversal(self):
        # Correct Host but attempt path traversal
        req = request.Request(f'{self.base_url}/../server.py', headers={'Host': f'127.0.0.1:{self.port}', 'Authorization': f'Bearer {self.token}'})
        with self.assertRaises(HTTPError) as cm:
            request.urlopen(req)
        self.assertEqual(cm.exception.code, 404)

    def test_start_without_confirm(self):
        # Record current job count
        jobs_before = json.loads(self._request('GET', '/jobs').read().decode())
        # Attempt to start without confirm flag
        cfg = {
            'model_path': str(self.temp_dir / 'shared' / 'llm' / 'dummy'),
            'train_file': str(self.temp_dir / 'shared' / 'llm' / 'dummy' / 'data.jsonl'),
            'output_dir': str(self.temp_dir / 'shared' / 'loras' / 'testout'),
            'lora_r': 8,
            'lora_alpha': 16,
            'learning_rate': 1e-4,
            'epochs': 1,
            'batch_size': 1,
            'gradient_accumulation': 1,
            'max_length': 16,
            'precision': 'fp16'
        }
        with self.assertRaises(HTTPError) as cm:
            self._request('POST', '/jobs/start', data=cfg)
        self.assertEqual(cm.exception.code, 400)
        # Ensure job list unchanged
        jobs_after = json.loads(self._request('GET', '/jobs').read().decode())
        self.assertEqual(len(jobs_before), len(jobs_after))

if __name__ == '__main__':
    unittest.main()
