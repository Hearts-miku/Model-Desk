import os
import json
import threading
import uuid
import time
import subprocess
from pathlib import Path
from typing import Dict, Any

# Import training utilities for validation
import training
import acceleration
validate_config = training.validate_config
validate_dataset = training.validate_dataset
inspect_model = training.inspect_model
inspect_environment = training.inspect_environment

class JobManager:
    def __init__(self):
        self.jobs: Dict[str, Dict[str, Any]] = {}
        self.lock = threading.Lock()
        self.base_dir = Path(os.getenv('LORA_STUDIO_WORKSPACE', str(Path(__file__).resolve().parents[2]))) / 'data' / 'lora-studio' / 'jobs'
        self.base_dir.mkdir(parents=True, exist_ok=True)
        self._load_existing_jobs()
        # Store running subprocesses separately (not persisted)
        self.processes: Dict[str, subprocess.Popen] = {}
        # Event to stop monitor thread (useful for tests)
        self._stop_event = threading.Event()
        # Start monitor thread to watch running processes
        self.monitor_thread = threading.Thread(target=self._monitor_jobs, daemon=True)
        self.monitor_thread.start()

    def _load_existing_jobs(self):
        for job_dir in self.base_dir.iterdir():
            if not job_dir.is_dir():
                continue
            meta_path = job_dir / 'metadata.json'
            if not meta_path.is_file():
                continue
            try:
                meta = json.loads(meta_path.read_text(encoding='utf-8'))
            except Exception:
                continue
            # If job was marked running, treat as interrupted
            if meta.get('status') == 'running':
                meta['status'] = 'interrupted'
                meta['end_time'] = time.time()
                meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding='utf-8')
            self.jobs[meta['id']] = meta
            # No process object persisted across restarts

    def _save_metadata(self, job_id: str):
        meta = self.jobs[job_id]
        job_dir = self.base_dir / job_id
        job_dir.mkdir(parents=True, exist_ok=True)
        (job_dir / 'metadata.json').write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding='utf-8')

    def _monitor_jobs(self):
        while not self._stop_event.is_set():
            with self.lock:
                for job_id, meta in list(self.jobs.items()):
                    proc = self.processes.get(job_id)
                    if proc and meta.get('status') == 'running':
                        ret = proc.poll()
                        if ret is not None:
                            # Process finished
                            meta['exit_code'] = ret
                            meta['end_time'] = time.time()
                            # Determine final status based on exit code and adapter files
                            if ret == 0:
                                out_dir = Path(meta.get('output_dir'))
                                cfg_file = Path(meta.get('config_path'))
                                # Ensure adapter files exist
                                if (out_dir / 'adapter_config.json').is_file() and (out_dir / 'adapter_model.safetensors').is_file():
                                    meta['status'] = 'completed'
                                else:
                                    meta['status'] = 'failed'
                            else:
                                meta['status'] = 'failed'
                            # Cleanup
                            self.processes.pop(job_id, None)
                            self._save_metadata(job_id)
            time.sleep(1)

    def _any_running(self) -> bool:
        return any(meta.get('status') == 'running' for meta in self.jobs.values())

    def start_job(self, config: Dict[str, Any]):
        # Validation steps similar to preview
        # 1. Config validation and normalization
        config = validate_config(config)
        # 2. Model inspection
        model_info = training.inspect_selected_model(config)
        # 3. Dataset validation
        dataset_info = validate_dataset(Path(config['train_file']).expanduser().resolve())
        if not dataset_info.get('valid', True):
            raise ValueError('Dataset validation failed: ' + '; '.join(dataset_info.get('errors', [])))
        # 4. Environment check (use provided python_exe if any)
        env_info = inspect_environment(config.get('python_exe'))
        if not env_info.get('ready', False):
            raise RuntimeError('Environment not ready: ' + ', '.join(env_info.get('missing', [])))
        operator_info = acceleration.inspect_acceleration(config, model_info)
        if not operator_info.get('ready'):
            raise RuntimeError('Acceleration not ready: ' + operator_info.get('error', 'operator check failed'))
        # Ensure output_dir under shared/loras and does not exist
        workspace_root = Path(os.getenv('LORA_STUDIO_WORKSPACE', str(Path(__file__).resolve().parents[2])))
        out_dir = training.validate_output_path(config.get('output_dir'))
        # Prevent concurrent jobs
        with self.lock:
            if self._any_running():
                raise RuntimeError('Another job is already running')
            # Generate unique job id
            job_id = str(uuid.uuid4())
            job_dir = self.base_dir / job_id
            job_dir.mkdir(parents=True, exist_ok=True)
            # Save snapshot config
            (job_dir / 'config.json').write_text(json.dumps(config, ensure_ascii=False, indent=2), encoding='utf-8')
            # Prepare log file
            log_path = job_dir / 'log.txt'
            log_file = log_path.open('w', encoding='utf-8')
            # Build command
            python_exe = training.resolve_python_executable(config.get('python_exe'))
            cmd = [python_exe, '-u', str(Path(__file__).parent / 'train_worker.py'), '--config', str(job_dir / 'config.json')]
            # Launch subprocess with error handling
            try:
                proc = subprocess.Popen(cmd, cwd=str(workspace_root), env=os.environ.copy(), stdout=log_file, stderr=log_file, shell=False)
            except Exception as e:
                log_file.write(f'Failed to start process: {e}\n')
                log_file.close()
                meta = {
                    'id': job_id,
                    'status': 'failed',
                    'start_time': time.time(),
                    'log_path': str(log_path),
                    'config_path': str(job_dir / 'config.json'),
                    'output_dir': str(out_dir),
                    'model_info': model_info,
                    'dataset_info': dataset_info,
                    'env_info': env_info,
                    'exit_code': None,
                    'end_time': time.time(),
                }
                self.jobs[job_id] = meta
                self._save_metadata(job_id)
                return job_id, meta
            # Close log file in parent (child has its own handle)
            log_file.close()
            # Store process separately
            self.processes[job_id] = proc
            # Record job metadata (without process object)
            meta = {
                'id': job_id,
                'status': 'running',
                'start_time': time.time(),
                'log_path': str(log_path),
                'config_path': str(job_dir / 'config.json'),
                'output_dir': str(out_dir),
                'model_info': model_info,
                'dataset_info': dataset_info,
                'env_info': env_info,
                'exit_code': None,
                'end_time': None,
            }
            self.jobs[job_id] = meta
            self._save_metadata(job_id)
            return job_id, meta

    def cancel_job(self, job_id: str):
        with self.lock:
            meta = self.jobs.get(job_id)
            if not meta:
                raise KeyError('Job not found')
            if meta.get('status') != 'running':
                raise RuntimeError('Job not running')
            proc = self.processes.get(job_id)
            if proc:
                proc.terminate()
                # Wait briefly
                try:
                    proc.wait(timeout=5)
                except Exception:
                    proc.kill()
                meta['status'] = 'canceled'
                meta['end_time'] = time.time()
                meta['exit_code'] = proc.returncode
                # Cleanup process reference
                self.processes.pop(job_id, None)
                self._save_metadata(job_id)
                return True
            else:
                raise RuntimeError('No process to cancel')

    def list_jobs(self):
        # Return shallow copy without process objects
        with self.lock:
            result = []
            for meta in self.jobs.values():
                copy = {k: v for k, v in meta.items() if k != 'process'}
                result.append(copy)
            return result

    def get_log(self, job_id: str) -> str:
        meta = self.jobs.get(job_id)
        if not meta:
            raise KeyError('Job not found')
        log_path = Path(meta.get('log_path'))
        if not log_path.is_file():
            return ''
        return log_path.read_text(encoding='utf-8')

# Method to stop monitor thread (for tests)
    def stop(self):
        self._stop_event.set()
        self.monitor_thread.join(timeout=2)

# Instantiate singleton
job_manager = JobManager()
