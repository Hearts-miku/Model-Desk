"""Check the fixed no-mmap policy without starting a model."""
import importlib.util
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from adapters import launch_payload
from launch_config import SCHEMA, validate_parameters


class MmapTests(unittest.TestCase):
    def params(self, **overrides):
        return dict(model_type='LLM', model_name='gpt-oss', model_engine='llama.cpp',
                    model_format='ggufv2', quantization='MXFP4', **overrides)

    def test_mmap_is_not_user_configurable(self):
        self.assertFalse({'use_mmap', 'load_mode'} & {f['key'] for f in SCHEMA['fields']})
        for override in ({'use_mmap': True}, {'use_mmap': False}, {'load_mode': 'mmap'}, {'load_mode': 'auto'}):
            with self.subTest(override=override), self.assertRaises(ValueError):
                validate_parameters(self.params(**override))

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
            for override in ({}, {'use_mmap': True, 'load_mode': 'mmap'}, {'load_mode': 'auto'}):
                with self.subTest(override=override):
                    payload = launch_payload({'uid': 'test', 'parameters': self.params()}, model)
                    self.assertEqual(payload['load_mode'], 'none')
                    self.assertIs(payload['use_mmap'], False)
                    # Even a stale/direct backend payload cannot re-enable mmap.
                    payload.update(override)
                    actor = SimpleNamespace(model_path=str(model), model_uid='test', _llamacpp_model_config=payload,
                                            model_family=SimpleNamespace(model_ability=['chat']))
                    process = Mock(pid=12345)
                    process.poll.return_value = None
                    with patch.object(native, 'ROOT', root), patch.object(native, 'Job'), \
                         patch.object(native.subprocess, 'Popen', return_value=process) as popen, \
                         patch.object(native, 'request', return_value={'status': 'ok'}):
                        try:
                            native.load(actor)
                            command = popen.call_args.args[0]
                            self.assertEqual(command.count('--load-mode'), 1)
                            self.assertEqual(command[command.index('--load-mode') + 1], 'none')
                            self.assertNotIn('--no-mmap', command)
                            self.assertEqual(command[command.index('--model') + 1], str(model))
                        finally:
                            native.stop(actor)
