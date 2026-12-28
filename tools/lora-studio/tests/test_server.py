import os, sys, unittest, subprocess, time, json, urllib.request, urllib.error, socket, pathlib, shutil, tempfile

SERVER_SCRIPT = pathlib.Path(__file__).resolve().parents[1] / 'server.py'
PYTHON = pathlib.Path('D:/AI models/tools/python/python.exe')
STATIC_DIR = pathlib.Path(__file__).resolve().parents[1] / 'static'

class LoRATest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # create temporary workspace
        cls.temp_dir = pathlib.Path(tempfile.mkdtemp())
        # copy sample jsonl for validation tests
        src_root = pathlib.Path('D:/AI models')
        shutil.copy2(src_root / 'tools/lora-studio/sample.jsonl', cls.temp_dir / 'sample.jsonl')
        # start server on random free port
        sock = socket.socket()
        sock.bind(('127.0.0.1', 0))
        cls.port = sock.getsockname()[1]
        sock.close()
        env = os.environ.copy()
        env['LORA_STUDIO_PORT'] = str(cls.port)
        env['LORA_STUDIO_WORKSPACE'] = str(cls.temp_dir)
        cls.proc = subprocess.Popen([str(PYTHON), '-u', str(SERVER_SCRIPT)], cwd=str(cls.temp_dir), env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        
        # wait for server ready
        time.sleep(2)
        cls.base_url = f'http://127.0.0.1:{cls.port}'
        # fetch token
        with urllib.request.urlopen(cls.base_url + '/token') as resp:
            cls.token = json.loads(resp.read().decode())['token']

    @classmethod
    def tearDownClass(cls):
        cls.proc.terminate()
        cls.proc.wait()
        shutil.rmtree(cls.temp_dir)

    def request(self, method, path, data=None, headers=None):
        req = urllib.request.Request(self.base_url + path, method=method)
        hdrs = {
            'Authorization': f'Bearer {self.token}',
            'Origin': f'http://127.0.0.1:{self.port}',
            'Host': f'127.0.0.1:{self.port}',
            'Content-Type': 'application/json',
        }
        if headers:
            hdrs.update(headers)
        for k, v in hdrs.items():
            req.add_header(k, v)
        if data is not None:
            req.data = json.dumps(data).encode('utf-8')
        try:
            with urllib.request.urlopen(req) as resp:
                body_bytes = resp.read()
                ctype = resp.headers.get('Content-Type', '')
                if 'application/json' in ctype:
                    body = json.loads(body_bytes.decode())
                else:
                    body = body_bytes.decode()
                return resp.getcode(), body
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode()

    def test_static_serving(self):
        # GET / should return index.html content exactly
        code, body = self.request('GET', '/')
        self.assertEqual(code, 200)
        expected_index = (STATIC_DIR / 'index.html').read_bytes().decode('utf-8')
        self.assertEqual(body, expected_index)
        # GET /app.js should return exact file content
        code, body = self.request('GET', '/app.js')
        self.assertEqual(code, 200)
        expected_js = (STATIC_DIR / 'app.js').read_bytes().decode('utf-8')
        self.assertEqual(body, expected_js)
        code, body = self.request('GET', '/language.js')
        self.assertEqual(code, 200)
        self.assertEqual(body, (STATIC_DIR / 'language.js').read_bytes().decode('utf-8'))
        # GET /style.css should return exact file content
        code, body = self.request('GET', '/style.css')
        self.assertEqual(code, 200)
        expected_css = (STATIC_DIR / 'style.css').read_bytes().decode('utf-8')
        self.assertEqual(body, expected_css)

    def test_invalid_config_parameters(self):
        bad_cfg = {
            "model_path": "D:/AI models/shared/llm/dummy.gguf",
            "train_file": str(pathlib.Path(self.temp_dir) / 'sample.jsonl'),
            "lora_r": -5,
            "precision": "bogus",
            "learning_rate": "NaN",
        }
        code, msg = self.request('POST', '/config', bad_cfg)
        self.assertEqual(code, 400)
        self.assertIn('lora_r must be >0', msg)

    def test_origin_host_check(self):
        cfg = {
            "model_path": "D:/AI models/shared/llm/dummy.gguf",
            "train_file": str(pathlib.Path(self.temp_dir) / 'sample.jsonl'),
        }
        # Wrong origin
        code, _ = self.request('POST', '/config', cfg, headers={'Origin': 'http://evil.example', 'Host': f'127.0.0.1:{self.port}'})
        self.assertEqual(code, 403)
        # Wrong host
        code, _ = self.request('POST', '/config', cfg, headers={'Origin': f'http://127.0.0.1:{self.port}', 'Host': 'evil.example'})
        self.assertEqual(code, 403)
        # Correct should succeed
        code, resp = self.request('POST', '/config', cfg)
        self.assertEqual(code, 200)
        self.assertEqual(resp.get('status'), 'saved')

    def test_preview_requires_existing_model(self):
        cfg = {
            "model_path": "D:/AI models/shared/llm/nonexistent.gguf",
            "train_file": str(pathlib.Path(self.temp_dir) / 'sample.jsonl'),
        }
        code, msg = self.request('POST', '/preview', cfg)
        self.assertEqual(code, 400)
        self.assertIn('Path outside workspace', msg)

    def test_jsonl_validation(self):
        # Valid file already present
        code, resp = self.request('POST', '/validate', {"train_file": str(pathlib.Path(self.temp_dir) / 'sample.jsonl')})
        self.assertEqual(code, 200)
        self.assertFalse(resp['valid'])
        self.assertIn(3, resp['errors'])
        # Empty file case
        empty_path = pathlib.Path(self.temp_dir) / 'empty.jsonl'
        empty_path.write_text('', encoding='utf-8')
        code, resp = self.request('POST', '/validate', {"train_file": str(empty_path)})
        self.assertEqual(code, 200)
        self.assertFalse(resp['valid'])
        self.assertIn('Empty file', resp['errors'])

if __name__ == '__main__':
    unittest.main()
