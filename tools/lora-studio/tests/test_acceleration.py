"""Operator selection and failure guards. CUDA, models and training are mocked."""
import json
from pathlib import Path
import subprocess
import sys
import types
import unittest
from unittest.mock import patch

sys.path.append(str(Path(__file__).resolve().parents[1]))
import acceleration
import training


class AccelerationTests(unittest.TestCase):
    def setUp(self):
        runtime = patch.object(acceleration, 'prepare_runtime')
        runtime.start()
        self.addCleanup(runtime.stop)
        self.cfg = {'model_path': 'model', 'train_file': 'data', 'precision': 'bf16', 'acceleration': 'qwen_fla'}
        self.model = {'loader': 'qwen3_5_text'}

    def test_legacy_configuration_defaults_to_none_without_subprocess(self):
        with patch.object(acceleration.subprocess, 'run') as run:
            self.assertTrue(acceleration.inspect_acceleration({}, {})['ready'])
            run.assert_not_called()

    def test_unknown_modes_are_rejected(self):
        for mode in ('auto', 'unknown', None, [], 1):
            with self.subTest(mode=mode), self.assertRaises(ValueError):
                training.validate_config({**self.cfg, 'acceleration': mode})

    def test_fp32_and_wrong_architecture_fail_before_probe(self):
        for cfg, model in (({**self.cfg, 'precision': 'fp32'}, self.model), (self.cfg, {'loader': 'llama'})):
            with patch.object(acceleration.subprocess, 'run') as run:
                self.assertFalse(acceleration.inspect_acceleration(cfg, model)['ready'])
                run.assert_not_called()

    def test_explicit_python_and_precision_reach_probe(self):
        completed = types.SimpleNamespace(returncode=0, stdout='noise\nLORA_OPERATOR_RESULT={"ready":true}\n', stderr='')
        with patch.object(acceleration.subprocess, 'run', return_value=completed) as run:
            self.assertTrue(acceleration.inspect_acceleration({**self.cfg, 'python_exe': 'custom-python'}, self.model)['ready'])
            args = run.call_args.args[0]
            self.assertEqual(args[0], 'custom-python')
            self.assertEqual(args[-2:], ['--probe', 'bf16'])
            self.assertNotIn('train_worker.py', ' '.join(args))

    def test_missing_dependency_timeout_and_bad_output_fail_closed(self):
        for output in ('LORA_OPERATOR_RESULT={"ready":false,"error":"missing fla"}', 'not json'):
            with patch.object(acceleration.subprocess, 'run', return_value=types.SimpleNamespace(returncode=1, stdout=output, stderr='failed')):
                self.assertFalse(acceleration.inspect_acceleration(self.cfg, self.model)['ready'])
        with patch.object(acceleration.subprocess, 'run', side_effect=subprocess.TimeoutExpired('probe', 180)):
            self.assertFalse(acceleration.inspect_acceleration(self.cfg, self.model)['ready'])

    def test_none_removes_installed_optional_kernels(self):
        module = types.SimpleNamespace(**{name: object() for name in acceleration._KERNELS})
        with patch.object(acceleration.importlib, 'import_module', return_value=module):
            result = acceleration.configure_worker({'acceleration': 'none'}, self.model)
        self.assertEqual(result['convolution'], 'pytorch')
        self.assertTrue(all(getattr(module, name) is None for name in acceleration._KERNELS))
        self.assertFalse(module.is_fast_path_available)

    def test_qwen_selection_enables_only_registered_kernels(self):
        module = types.SimpleNamespace()
        chunk, recurrent, norm = object(), object(), object()
        fake_modules = {
            'torch': types.SimpleNamespace(cuda=types.SimpleNamespace(is_available=lambda: True)),
            'fla.modules': types.SimpleNamespace(FusedRMSNormGated=norm),
            'fla.ops.gated_delta_rule': types.SimpleNamespace(chunk_gated_delta_rule=chunk, fused_recurrent_gated_delta_rule=recurrent),
        }
        with patch.object(acceleration.importlib, 'import_module', return_value=module), patch.dict(sys.modules, fake_modules):
            result = acceleration.configure_worker(self.cfg, self.model)
        self.assertIs(module.chunk_gated_delta_rule, chunk)
        self.assertIs(module.FusedRMSNormGated, norm)
        self.assertIsNone(module.causal_conv1d_fn)
        self.assertFalse(result['full_fast_path'])

    def test_worker_fails_without_cuda(self):
        with patch.object(acceleration.importlib, 'import_module', return_value=types.SimpleNamespace()), \
             patch.dict(sys.modules, {'torch': types.SimpleNamespace(cuda=types.SimpleNamespace(is_available=lambda: False))}):
            with self.assertRaisesRegex(RuntimeError, 'CUDA'):
                acceleration.configure_worker(self.cfg, self.model)
