import os
import shutil
import tempfile
import json
import time
import unittest
from unittest import mock
from pathlib import Path

# Import JobManager class (not the singleton) for fresh instances
# Ensure the lora-studio package directory is on sys.path
import sys
from pathlib import Path
sys.path.append(str(Path(__file__).resolve().parents[1]))
from jobs import JobManager

# Helper FakeProcess
class FakeProcess:
    def __init__(self, returncode=0, poll_side_effect=None):
        self._returncode = returncode
        self._terminated = False
        self._killed = False
        # poll_side_effect can be a list of values returned sequentially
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

class JobManagerTest(unittest.TestCase):
    def setUp(self):
        # temporary workspace
        self.temp_dir = Path(tempfile.mkdtemp())
        os.environ['LORA_STUDIO_WORKSPACE'] = str(self.temp_dir)
        # shared/loras directory
        (self.temp_dir / 'shared' / 'loras').mkdir(parents=True)
        # dummy model dir
        self.model_dir = self.temp_dir / 'shared' / 'model'
        self.model_dir.mkdir(parents=True)
        # create minimal model files to satisfy inspect_model (if called)
        (self.model_dir / 'config.json').write_text(json.dumps({"model_type": "causal"}), encoding='utf-8')
        # dummy train file
        self.train_file = self.temp_dir / 'train.jsonl'
        self.train_file.write_text('{"instruction":"test","output":"ok"}\n', encoding='utf-8')
        # Patch training validation functions
        self.patcher_cfg = mock.patch('jobs.validate_config', lambda cfg: cfg)
        self.patcher_dataset = mock.patch('jobs.validate_dataset', lambda path: {'valid': True})
        self.patcher_model = mock.patch('jobs.training.inspect_selected_model', lambda cfg: {'info': 'ok'})
        self.patcher_env = mock.patch('jobs.inspect_environment', lambda python_exe=None: {'ready': True, 'packages': {}, 'missing': []})
        self.patcher_cfg.start()
        self.patcher_dataset.start()
        self.patcher_model.start()
        self.patcher_env.start()
        # Create fresh manager
        self.manager = JobManager()

    def test_failed_operator_check_prevents_job_creation(self):
        cfg = self._make_config('operator-failure', {'acceleration': 'qwen_fla', 'precision': 'bf16'})
        with mock.patch('jobs.acceleration.inspect_acceleration', return_value={'ready': False, 'error': 'kernel failed'}), \
             mock.patch('jobs.subprocess.Popen') as launch:
            with self.assertRaisesRegex(RuntimeError, 'Acceleration not ready'):
                self.manager.start_job(cfg)
            launch.assert_not_called()
            self.assertEqual(list(self.manager.base_dir.iterdir()), [])

    def tearDown(self):
        self.patcher_cfg.stop()
        self.patcher_dataset.stop()
        self.patcher_model.stop()
        self.patcher_env.stop()
        self.manager.stop()
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def _make_config(self, output_subdir, extra=None):
        cfg = {
            'model_path': str(self.model_dir),
            'train_file': str(self.train_file),
            'output_dir': str(self.temp_dir / 'shared' / 'loras' / output_subdir),
            'lora_r': 8,
            'lora_alpha': 16,
            'learning_rate': 1e-4,
            'epochs': 1,
            'batch_size': 1,
            'gradient_accumulation': 1,
            'max_length': 16,
            'precision': 'fp16'
        }
        if extra:
            cfg.update(extra)
        return cfg

    def test_successful_job_completion_with_adapter(self):
        # Fake process finishes immediately with returncode 0
        with mock.patch('jobs.subprocess.Popen', return_value=FakeProcess(returncode=0)):
            job_id, meta = self.manager.start_job(self._make_config('run_success'))
            # Create adapter files before monitor picks up
            out_dir = Path(meta['output_dir'])
            out_dir.mkdir(parents=True)
            (out_dir / 'adapter_config.json').write_text('{}', encoding='utf-8')
            (out_dir / 'adapter_model.safetensors').write_text('', encoding='utf-8')
            # Wait for monitor to process
            time.sleep(2)
            self.assertEqual(self.manager.jobs[job_id]['status'], 'completed')

    def test_job_cancellation(self):
        # Process that stays running (poll returns None)
        with mock.patch('jobs.subprocess.Popen', return_value=FakeProcess(returncode=0, poll_side_effect=[None, None])):
            job_id, _ = self.manager.start_job(self._make_config('run_cancel'))
            # Cancel the job
            result = self.manager.cancel_job(job_id)
            self.assertTrue(result)
            self.assertEqual(self.manager.jobs[job_id]['status'], 'canceled')

    def test_concurrent_job_rejection(self):
        with mock.patch('jobs.subprocess.Popen', return_value=FakeProcess(returncode=0, poll_side_effect=[None])):
            self.manager.start_job(self._make_config('run1'))
            with self.assertRaises(RuntimeError):
                self.manager.start_job(self._make_config('run2'))

    def test_dataset_validation_failure(self):
        # Patch dataset validator to return invalid
        with mock.patch('jobs.validate_dataset', return_value={'valid': False, 'errors': ['Empty file']}):
            with self.assertRaises(ValueError) as ctx:
                self.manager.start_job(self._make_config('run_invalid'))
            self.assertIn('Dataset validation failed', str(ctx.exception))

    def test_completion_without_adapter_fails(self):
        # Process finishes with exit code 0 but no adapter files created
        with mock.patch('jobs.subprocess.Popen', return_value=FakeProcess(returncode=0)):
            job_id, meta = self.manager.start_job(self._make_config('run_no_adapter'))
            # Ensure output dir exists (worker would create it, but we simulate)
            Path(meta['output_dir']).mkdir(parents=True)
            time.sleep(2)
            self.assertEqual(self.manager.jobs[job_id]['status'], 'failed')

    def test_restart_interrupted_job(self):
        # Simulate a job metadata left as running on disk
        job_dir = self.manager.base_dir / 'restart_job'
        job_dir.mkdir(parents=True)
        meta = {
            'id': 'restart_job',
            'status': 'running',
            'output_dir': str(self.temp_dir / 'shared' / 'loras' / 'run_restart'),
            'log_path': str(job_dir / 'log.txt'),
            'config_path': str(job_dir / 'config.json'),
            'model_info': {},
            'dataset_info': {},
            'env_info': {},
            'start_time': time.time(),
            'end_time': None,
            'exit_code': None,
        }
        (job_dir / 'metadata.json').write_text(json.dumps(meta), encoding='utf-8')
        # Create new manager instance which should load and mark interrupted
        new_manager = JobManager()
        self.assertIn('restart_job', new_manager.jobs)
        self.assertEqual(new_manager.jobs['restart_job']['status'], 'interrupted')
        new_manager.stop()
