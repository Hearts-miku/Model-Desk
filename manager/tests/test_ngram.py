"""Check the fixed no-mmap policy without starting a model."""
import importlib.util
import struct
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from adapters import launch_payload
from launch_config import QWEN4_MAX_CONTEXT, QWEN4_MODEL, SCHEMA, validate_parameters
from ngram_placement import gpu_placement_warning


class NgramTests(unittest.TestCase):
    def test_gpu_warning_uses_actual_table_type_and_width(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            (root / 'configs').mkdir()
            config = root / 'configs/llamacpp-worker.json'
            config.write_text('{"version":"b12973"}')
            (root / 'shared').mkdir()
            first = root / 'shared/model-00001-of-00002.gguf'
            second = root / 'shared/model-00002-of-00002.gguf'
            model = {'format': 'GGUF', 'path': str(first),
                     'files': [{'path': str(first)}, {'path': str(second)}]}
            first.write_bytes(struct.pack('<4sIQQ', b'GGUF', 3, 0, 0))
            name = b'per_layer_token_embd.weight'
            header = struct.pack('<4sIQQ', b'GGUF', 3, 1, 1)
            header += struct.pack('<Q4sIIQQ3s', 4, b'test', 9, 8, 1, 3, b'abc')
            header += struct.pack('<Q', len(name)) + name
            for tensor_type, width, expected in [(20, 128, True), (20, 256, False),
                                                (7, 128, False), (8, 128, False), (39, 128, True)]:
                with self.subTest(tensor_type=tensor_type, width=width):
                    second.write_bytes(header + struct.pack('<IQQIQ', 2, width, 100, tensor_type, 0))
                    self.assertEqual(bool(gpu_placement_warning(root, model)), expected)
            config.write_text('{"version":"unknown"}')
            self.assertIsNone(gpu_placement_warning(root, model))
            config.write_text('{"version":"b12973"}')
            second.write_bytes(header)
            self.assertIsNone(gpu_placement_warning(root, model))

    def params(self, **overrides):
        return dict(model_type='LLM', model_name='gpt-oss', model_engine='llama.cpp',
                    model_format='ggufv2', quantization='MXFP4', **overrides)

    def test_validation(self):
        field=next(f for f in SCHEMA['fields'] if f['key']=='ngram_enabled')
        self.assertIs(field['default'], True)
        for value in ('false', 0, None):
            with self.assertRaises(ValueError):validate_parameters(self.params(ngram_enabled=value))
        with self.assertRaises(ValueError):
            validate_parameters(self.params(ngram_table_cpu=True))
        qwen4 = dict(self.params(), model_name=QWEN4_MODEL, quantization='UD-Q4_K_M')
        validate_parameters(dict(qwen4, context_length=QWEN4_MAX_CONTEXT))
        for placement in ('auto', 'cpu', 'gpu'):
            validate_parameters(dict(qwen4, ngram_table_placement=placement))
        with self.assertRaises(ValueError):
            validate_parameters(dict(qwen4, ngram_table_placement='invalid'))
        with self.assertRaises(ValueError):
            validate_parameters(dict(qwen4, ngram_table_cpu=True, ngram_table_placement='gpu'))
        with self.assertRaises(ValueError):
            validate_parameters(dict(qwen4, context_length=QWEN4_MAX_CONTEXT + 1))
        for engine in ('vLLM','Transformers'):
            params=self.params(ngram_enabled=False)
            params.update(model_engine=engine,model_format='pytorch',quantization='none')
            with self.assertRaises(ValueError):validate_parameters(params)

    def test_profile_to_native_command(self):
        source = Path(__file__).resolve().parents[2] / 'tools/backends/llama.cpp/windows-adapter/native_model.py'
        spec = importlib.util.spec_from_file_location('native_mmap_test', source)
        native = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(native)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            model = root / 'shared/model.gguf'
            model.parent.mkdir()
            model.write_bytes(b'GGUFtest')
            (root / 'configs/private').mkdir(parents=True)
            (root / 'configs/llamacpp-speculative.json').write_text('{"version":1,"models":{"test":{"type":"ngram-simple","size_n":12,"size_m":48,"min_hits":1}}}')
            for override in ({}, {'ngram_enabled': True}, {'ngram_enabled': False},
                             {'ngram_enabled': False, 'ngram_table_cpu': True},
                             {'ngram_enabled': False, 'ngram_table_cpu': False},
                             {'ngram_enabled': False, 'ngram_table_placement': 'auto'},
                             {'ngram_enabled': False, 'ngram_table_placement': 'cpu'},
                             {'ngram_enabled': False, 'ngram_table_placement': 'gpu'},
                             {'ngram_enabled': False, 'ngram_table_cpu': True, 'request_limits': 2}):
                with self.subTest(override=override):
                    parameters = self.params(**override)
                    if 'ngram_table_cpu' in override or 'ngram_table_placement' in override:
                        parameters.update(model_name=QWEN4_MODEL, quantization='UD-Q4_K_M', context_length=QWEN4_MAX_CONTEXT)
                    payload = launch_payload({'uid': 'test', 'parameters': parameters}, model)
                    self.assertEqual(payload['load_mode'], 'none')
                    self.assertIs(payload['use_mmap'], False)
                    # Even a stale/direct backend payload cannot re-enable mmap.
                    self.assertIs(payload['ngram_enabled'],override.get('ngram_enabled',True))
                    actor = SimpleNamespace(model_path=str(model), model_uid='test', _llamacpp_model_config=payload,
                                            quantization=parameters['quantization'],
                                            model_family=SimpleNamespace(model_ability=['chat'], model_name=parameters['model_name'],
                                                                         context_length=QWEN4_MAX_CONTEXT))
                    process = Mock(pid=12345)
                    process.poll.return_value = None
                    with patch.object(native, 'ROOT', root), patch.object(native, 'Job'), \
                         patch.object(native.subprocess, 'Popen', return_value=process) as popen, \
                         patch.object(native, 'request', return_value={'status': 'ok'}):
                        try:
                            native.load(actor)
                            command = popen.call_args.args[0]
                            parallel = override.get('request_limits', 1)
                            self.assertEqual(command[command.index('--parallel') + 1], str(parallel))
                            self.assertEqual('--no-kv-unified' in command, parallel > 1)
                            self.assertEqual(command.count('--load-mode'), 1)
                            self.assertEqual(command[command.index('--load-mode') + 1], 'none')
                            self.assertEqual(command.count('--spec-type'),1)
                            self.assertEqual(command[command.index('--spec-type')+1], 'ngram-simple' if override.get('ngram_enabled',True) else 'none')
                            placement = override.get('ngram_table_placement')
                            if 'ngram_table_cpu' in override:
                                placement = 'cpu' if override['ngram_table_cpu'] else 'gpu'
                            if placement in ('cpu','gpu'):
                                self.assertEqual(payload['ngram_table_placement'], placement)
                                self.assertEqual(command[command.index('--override-tensor') + 1], 'per_layer_token_embd=' + ('CPU' if placement == 'cpu' else 'CUDA0'))
                                self.assertEqual(command[command.index('--lazy-mode') + 1], 'off')
                                self.assertEqual(command[command.index('--ctx-size') + 1], str(QWEN4_MAX_CONTEXT * parallel))
                            else:
                                self.assertNotIn('--override-tensor', command)
                                self.assertNotIn('--lazy-mode', command)
                            if override.get('ngram_enabled',True):
                                self.assertEqual(command[command.index('--spec-ngram-simple-size-m')+1],'48')
                            self.assertEqual(command[command.index('--model') + 1], str(model))
                        finally:
                            native.stop(actor)
