"""Path-handling regression tests for the new input-models / output-models roots.

Covers:
- inspect_model recognises models under tools/lora-studio/input-models
- JobManager.start_job accepts output paths under output-models and shared/loras
- Existing output dirs, outside-root and symlink-escape paths are rejected
  (no Popen is called)
- A minimal integration test hits the /models and /defaults endpoints via
  an actual HTTPServer (not subprocess) with proper lifecycle management
"""
import json
import os
import shutil
import socket
import sys
import tempfile
import threading
import time
import unittest
from http.server import HTTPServer
from pathlib import Path
from unittest import mock

# Ensure lora-studio is importable — tests/ parent is lora-studio itself
sys.path.append(str(Path(__file__).resolve().parents[1]))

import training
import importlib
training = importlib.reload(training)

from jobs import JobManager
import server as server_mod
from server import LoRAHandler, run_server


# ── FakeProcess ─────────────────────────────────────────────────────────
class FakeProcess:
    def __init__(self, returncode=0, poll_side_effect=None):
        self._returncode = returncode
        self._terminated = False
        self._killed = False
        self._poll_vals = poll_side_effect or []
        self._poll_index = 0
        self.returncode = returncode

    def poll(self):
        if self._poll_index < len(self._poll_vals):
            val = self._poll_vals[self._poll_index]
            self._poll_index += 1
            return val
        return self._returncode

    def wait(self, timeout=None):
        return self._returncode

    def terminate(self):
        self._terminated = True

    def kill(self):
        self._killed = True


# ── Helpers ─────────────────────────────────────────────────────────────
def _make_model_dir(ws, subdir, cfg_dict=None):
    model_path = ws / subdir
    model_path.mkdir(parents=True, exist_ok=True)
    cfg = cfg_dict or {"architectures": ["LlamaForCausalLM"]}
    (model_path / 'config.json').write_text(
        json.dumps(cfg), encoding='utf-8')
    (model_path / 'tokenizer.json').write_text('{}', encoding='utf-8')
    (model_path / 'model.safetensors').write_text('', encoding='utf-8')
    return model_path


def _make_train_file(ws):
    path = ws / 'train.jsonl'
    path.write_text('{"instruction":"test","output":"ok"}\n', encoding='utf-8')
    return path


def _make_config(ws, model_path, output_path):
    return {
        'model_path': str(model_path),
        'train_file': str(_make_train_file(ws)),
        'output_dir': str(output_path),
        'lora_r': 8, 'lora_alpha': 16,
        'learning_rate': 1e-4, 'epochs': 1,
        'batch_size': 1, 'gradient_accumulation': 1,
        'max_length': 16, 'precision': 'fp16',
    }


# ── TestInspectModelNewRoots ───────────────────────────────────────────
class TestInspectModelNewRoots(unittest.TestCase):
    """inspect_model with tools/lora-studio/input-models."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.orig_ws = os.environ.get('LORA_STUDIO_WORKSPACE')
        os.environ['LORA_STUDIO_WORKSPACE'] = str(self.tmp)

    def tearDown(self):
        os.environ.pop('LORA_STUDIO_WORKSPACE', None)
        if self.orig_ws:
            os.environ['LORA_STUDIO_WORKSPACE'] = self.orig_ws
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _prepare_input_model(self, name='test_model', arch='LlamaForCausalLM',
                             extra_cfg=None):
        inp = self.tmp / 'tools' / 'lora-studio' / 'input-models'
        inp.mkdir(parents=True, exist_ok=True)
        model = inp / name
        model.mkdir(parents=True)
        cfg = {"architectures": [arch]}
        if extra_cfg:
            cfg.update(extra_cfg)
        (model / 'config.json').write_text(
            json.dumps(cfg), encoding='utf-8')
        (model / 'tokenizer.json').write_text('{}', encoding='utf-8')
        (model / 'model.safetensors').write_text('', encoding='utf-8')
        return model

    def test_input_model_path_allowed(self):
        """Model under input-models passes inspect_model (returns info)."""
        model = self._prepare_input_model()
        info = training.inspect_model(str(model))
        self.assertEqual(info['type'], 'causal_lm')
        self.assertEqual(Path(info['model_path']), model.resolve())

    def test_input_model_rejects_missing_config(self):
        inp = self.tmp / 'tools' / 'lora-studio' / 'input-models'
        inp.mkdir(parents=True, exist_ok=True)
        bad = inp / 'broken'
        bad.mkdir(parents=True)
        (bad / 'tokenizer.json').write_text('{}', encoding='utf-8')
        (bad / 'model.safetensors').write_text('', encoding='utf-8')
        with self.assertRaises(ValueError) as ctx:
            training.inspect_model(str(bad))
        self.assertIn('config.json', str(ctx.exception))

    def test_input_model_rejects_gguf(self):
        model = self._prepare_input_model(name='gguf_model')
        (model / 'weights.gguf').write_text('fake', encoding='utf-8')
        with self.assertRaises(ValueError) as ctx:
            training.inspect_model(str(model))
        self.assertIn('GGUF', str(ctx.exception))

    def test_input_model_rejects_quantized(self):
        model = self._prepare_input_model(
            name='quant_model',
            extra_cfg={"quantization_config": {"backend": "bitsandbytes"}})
        with self.assertRaises(ValueError) as ctx:
            training.inspect_model(str(model))
        self.assertIn('Quantized', str(ctx.exception))

    def test_input_model_rejects_non_causal(self):
        model = self._prepare_input_model(name='bert_model', arch='BertModel')
        with self.assertRaises(ValueError) as ctx:
            training.inspect_model(str(model))
        self.assertIn('causal', str(ctx.exception).lower())

    def test_input_model_rejects_symlink_escape(self):
        inp = self.tmp / 'tools' / 'lora-studio' / 'input-models'
        inp.mkdir(parents=True, exist_ok=True)
        target = self.tmp / 'outside_target'
        target.mkdir(parents=True)
        link = inp / 'link_out'
        try:
            link.symlink_to(target, target_is_directory=True)
        except (OSError, NotImplementedError) as exc:
            self.skipTest(f'Symlink creation not supported: {exc}')
        with self.assertRaises(ValueError) as ctx:
            training.inspect_model(str(link))
        self.assertIn('symlink', str(ctx.exception).lower())
        link.unlink()

    def test_input_model_outside_root_rejected(self):
        """Path not under shared or input-models is rejected."""
        fake = self.tmp / 'random' / 'model'
        fake.mkdir(parents=True, exist_ok=True)
        with self.assertRaises(ValueError) as ctx:
            training.inspect_model(str(fake))
        self.assertIn('input-models', str(ctx.exception))


# ── TestOutputPathValidationJobManager ─────────────────────────────────
class TestOutputPathValidationJobManager(unittest.TestCase):
    """JobManager.start_job output-dir validation for both roots."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.orig_ws = os.environ.get('LORA_STUDIO_WORKSPACE')
        os.environ['LORA_STUDIO_WORKSPACE'] = str(self.tmp)
        (self.tmp / 'shared' / 'loras').mkdir(parents=True, exist_ok=True)
        (self.tmp / 'tools' / 'lora-studio' / 'output-models').mkdir(
            parents=True, exist_ok=True)
        self.model_dir = _make_model_dir(self.tmp, 'shared/model', {})
        self.train_file = _make_train_file(self.tmp)
        self.patch_cfg = mock.patch('jobs.validate_config', lambda c: c)
        self.patch_ds = mock.patch('jobs.validate_dataset',
                                   return_value={'valid': True})
        self.patch_model = mock.patch('jobs.training.inspect_selected_model',
                                      return_value={'info': 'ok'})
        self.patch_env = mock.patch('jobs.inspect_environment',
                                    return_value={'ready': True, 'packages': {}, 'missing': []})
        self.patch_cfg.start()
        self.patch_ds.start()
        self.patch_model.start()
        self.patch_env.start()
        self.manager = JobManager()

    def tearDown(self):
        self.patch_cfg.stop()
        self.patch_ds.stop()
        self.patch_model.stop()
        self.patch_env.stop()
        self.manager.stop()
        os.environ.pop('LORA_STUDIO_WORKSPACE', None)
        if self.orig_ws:
            os.environ['LORA_STUDIO_WORKSPACE'] = self.orig_ws
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _cfg(self, output_subdir, output_root='shared/loras'):
        root = self.tmp / output_root
        out = root / output_subdir
        return _make_config(self.tmp, self.model_dir, out), out

    def test_output_path_allowed_new_root(self):
        """Output under output-models is accepted."""
        cfg, out = self._cfg('new_adapter_1', 'tools/lora-studio/output-models')
        with mock.patch('jobs.subprocess.Popen',
                        return_value=FakeProcess(returncode=0)):
            job_id, meta = self.manager.start_job(cfg)
        self.assertEqual(meta['status'], 'running')

    def test_output_path_allowed_shared_loras(self):
        """Output under shared/loras is still accepted."""
        cfg, out = self._cfg('new_adapter_2', 'shared/loras')
        with mock.patch('jobs.subprocess.Popen',
                        return_value=FakeProcess(returncode=0)):
            job_id, meta = self.manager.start_job(cfg)
        self.assertEqual(meta['status'], 'running')

    def test_existing_output_dir_rejected_new_root(self):
        """Existing dir under output-models raises ValueError."""
        cfg, out = self._cfg('existing_adapter', 'tools/lora-studio/output-models')
        out.mkdir(parents=True, exist_ok=True)
        with self.assertRaises(ValueError) as ctx:
            self.manager.start_job(cfg)
        self.assertIn('already exists', str(ctx.exception))
        # Popen must NOT be called
        # (validation fails before Popen is reached)

    def test_existing_output_dir_rejected_shared_root(self):
        """Existing dir under shared/loras raises ValueError."""
        cfg, out = self._cfg('existing_shared', 'shared/loras')
        out.mkdir(parents=True, exist_ok=True)
        with self.assertRaises(ValueError) as ctx:
            self.manager.start_job(cfg)
        self.assertIn('already exists', str(ctx.exception))

    def test_outside_root_rejected(self):
        """Output path outside both roots is rejected."""
        out = self.tmp / 'random' / 'output'
        cfg = _make_config(self.tmp, self.model_dir, out)
        with self.assertRaises(ValueError) as ctx:
            self.manager.start_job(cfg)
        msg = str(ctx.exception).lower()
        self.assertTrue('output-models' in msg or 'shared' in msg)

    def test_symlink_escape_output_rejected(self):
        """Symlink output pointing outside roots is rejected."""
        real = self.tmp / 'outside_out'
        real.mkdir(parents=True)
        link = self.tmp / 'tools' / 'lora-studio' / 'output-models' / 'link_out'
        link.parent.mkdir(parents=True, exist_ok=True)
        try:
            link.symlink_to(real, target_is_directory=True)
        except (OSError, NotImplementedError) as exc:
            self.skipTest(f'Symlink creation not supported: {exc}')
        cfg = _make_config(self.tmp, self.model_dir, link)
        with self.assertRaises(ValueError) as ctx:
            self.manager.start_job(cfg)
        self.assertIn('symlink', str(ctx.exception).lower())
        link.unlink()

    def test_output_root_itself_rejected(self):
        """Root dir itself is rejected (already exists, would overwrite)."""
        root = self.tmp / 'tools' / 'lora-studio' / 'output-models'
        cfg = _make_config(self.tmp, self.model_dir, root)
        with self.assertRaises(ValueError) as ctx:
            self.manager.start_job(cfg)
        self.assertIn('already exists', str(ctx.exception))

    def test_popen_not_called_on_validation_failure(self):
        """Popen must never be called when validation fails."""
        root = self.tmp / 'tools' / 'lora-studio' / 'output-models'
        cfg = _make_config(self.tmp, self.model_dir, root)
        with mock.patch('jobs.subprocess.Popen') as mock_popen:
            with self.assertRaises(ValueError):
                self.manager.start_job(cfg)
            mock_popen.assert_not_called()

    def test_existing_output_popen_not_called(self):
        """Existing output dir rejection must also skip Popen."""
        cfg, out = self._cfg('existing_adapter', 'tools/lora-studio/output-models')
        out.mkdir(parents=True, exist_ok=True)
        with mock.patch('jobs.subprocess.Popen') as mock_popen:
            with self.assertRaises(ValueError):
                self.manager.start_job(cfg)
            mock_popen.assert_not_called()

    def test_outside_root_popen_not_called(self):
        """Outside-root rejection must also skip Popen."""
        out = self.tmp / 'random' / 'output'
        cfg = _make_config(self.tmp, self.model_dir, out)
        with mock.patch('jobs.subprocess.Popen') as mock_popen:
            with self.assertRaises(ValueError):
                self.manager.start_job(cfg)
            mock_popen.assert_not_called()


# ── TestDefaultMetadataViaHTTP ─────────────────────────────────────────
class TestDefaultMetadataViaHTTP(unittest.TestCase):
    """Integration test: hit /models and /defaults via real HTTPServer."""

    _server = None
    _server_thread = None
    _port = None

    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp())
        cls.orig_ws = os.environ.get('LORA_STUDIO_WORKSPACE')
        os.environ['LORA_STUDIO_WORKSPACE'] = str(cls.tmp)
        # Prepare input-models with valid model
        inp = cls.tmp / 'tools' / 'lora-studio' / 'input-models'
        inp.mkdir(parents=True, exist_ok=True)
        model = inp / 'http_test_model'
        model.mkdir(parents=True)
        (model / 'config.json').write_text(
            json.dumps({"architectures": ["Qwen3ForCausalLM"]}),
            encoding='utf-8')
        (model / 'tokenizer.json').write_text('{}', encoding='utf-8')
        (model / 'model.safetensors').write_text('', encoding='utf-8')
        # GGUF model (unsupported)
        gguf = inp / 'gguf_model'
        gguf.mkdir(parents=True)
        (gguf / 'config.json').write_text(
            json.dumps({"architectures": ["LlamaForCausalLM"]}),
            encoding='utf-8')
        (gguf / 'tokenizer.json').write_text('{}', encoding='utf-8')
        (gguf / 'model.safetensors').write_text('', encoding='utf-8')
        (gguf / 'weights.gguf').write_text('x', encoding='utf-8')

        # Patch server.WORKSPACE_ROOT so the handler uses our temp dir
        cls.patch_ws = mock.patch.object(server_mod, 'WORKSPACE_ROOT', cls.tmp)
        cls.patch_ws.start()

        # Find free port
        cls._sock = socket.socket()
        cls._sock.bind(('127.0.0.1', 0))
        cls._port = cls._sock.getsockname()[1]
        cls._sock.close()

        LoRAHandler.static_dir = Path(__file__).resolve().parents[1] / 'static'
        cls._server = HTTPServer(('127.0.0.1', cls._port), LoRAHandler)

        cls._server_thread = threading.Thread(target=cls._server.serve_forever)
        cls._server_thread.daemon = True
        cls._server_thread.start()
        time.sleep(0.5)

    @classmethod
    def tearDownClass(cls):
        if cls._server:
            cls._server.shutdown()
            cls._server.server_close()
            cls._server_thread.join(timeout=3)
        cls.patch_ws.stop()
        os.environ.pop('LORA_STUDIO_WORKSPACE', None)
        if cls.orig_ws:
            os.environ['LORA_STUDIO_WORKSPACE'] = cls.orig_ws
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def _get(self, path):
        import http.client
        conn = http.client.HTTPConnection('127.0.0.1', self.__class__._port, timeout=5)
        conn.request('GET', path)
        resp = conn.getresponse()
        body = resp.read().decode('utf-8')
        conn.close()
        return resp.status, body

    def test_models_endpoint_includes_input_models(self):
        status, body = self._get('/models')
        self.assertEqual(status, 200)
        data = json.loads(body)
        names = [m['name'] for m in data]
        self.assertIn('http_test_model', names)
        entry = [m for m in data if m['name'] == 'http_test_model'][0]
        self.assertTrue(entry['supported'])
        self.assertIn('input-models', entry['path'])

    def test_models_endpoint_shows_gguf_unsupported(self):
        status, body = self._get('/models')
        self.assertEqual(status, 200)
        data = json.loads(body)
        entry = [m for m in data if m['name'] == 'gguf_model']
        self.assertEqual(len(entry), 1)
        self.assertFalse(entry[0]['supported'])
        self.assertIn('GGUF', entry[0]['reason'])

    def test_models_endpoint_selected_directory(self):
        from urllib.parse import urlencode
        selected = self.tmp / 'tools/lora-studio/input-models/http_test_model'
        status, body = self._get('/models?' + urlencode({'model_input_dir': str(selected)}))
        self.assertEqual(status, 200)
        self.assertEqual([m['name'] for m in json.loads(body)], ['http_test_model'])
        status, body = self._get('/models?' + urlencode({'model_input_dir': str(self.tmp / 'outside')}))
        self.assertEqual(status, 400)
        self.assertIn('model_input_dir', json.loads(body)['error'])

    def test_defaults_endpoint(self):
        """GET /defaults returns exact expected paths."""
        status, body = self._get('/defaults')
        self.assertEqual(status, 200)
        data = json.loads(body)
        expected_input = str(self.tmp / 'tools' / 'lora-studio' / 'input-models')
        expected_output = str(self.tmp / 'tools' / 'lora-studio' / 'output-models')
        self.assertEqual(data['model_input_dir'], expected_input)
        self.assertEqual(data['model_output_dir'], expected_output)
        dataset_root = self.tmp / 'tools' / 'lora-studio' / 'datasets'
        self.assertEqual(data['data_input_dir'], str(dataset_root))
        self.assertEqual(data['default_train_file'], '')
        dataset_root.mkdir(parents=True, exist_ok=True)
        sample = dataset_root / 'ui-verification.jsonl'
        try:
            sample.write_text('{"output":"test"}\n', encoding='utf-8')
            status, body = self._get('/defaults')
            self.assertEqual(status, 200)
            self.assertEqual(json.loads(body)['default_train_file'], str(sample))
        finally:
            sample.unlink(missing_ok=True)
        self.assertIn('default_python_exe', data)


# ── Main ───────────────────────────────────────────────────────────────
if __name__ == '__main__':
    unittest.main()
