from contextlib import ExitStack
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
import unittest
from unittest.mock import patch

from app import App
from core import atomic_json
from services import Services, process_stamp


class ServiceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.services = Services(self.root)

    def tearDown(self):
        self.tmp.cleanup()

    def test_recycled_pid_is_not_owned(self):
        atomic_json(self.services.directory/'comfyui.json', {'pid':123, 'stamp':100})
        with patch('services.process_stamp', return_value=200):
            self.assertFalse(self.services.status('comfyui')['managed'])
            with self.assertRaises(ValueError):
                self.services.stop('comfyui')

    def test_unknown_or_uninstalled_backend_cannot_start(self):
        with self.assertRaises(ValueError): self.services.start('unknown')
        with self.assertRaises(ValueError): self.services.start('comfyui')

    def test_credential_is_bound_to_endpoint_and_not_in_state(self):
        import json
        app = App(self.root)
        atomic_json(self.root/'configs/private/xinference-access.json',
                    {'endpoint':'http://127.0.0.1:9997','api_key':'test-secret-not-for-export'})
        self.assertEqual(app.backend_key('xinference','http://127.0.0.1:9997'),'test-secret-not-for-export')
        self.assertIsNone(app.backend_key('xinference','http://127.0.0.1:9998'))
        self.assertIsNone(app.backend_key('comfyui','http://127.0.0.1:9997'))
        self.assertNotIn('test-secret-not-for-export',json.dumps(app.snapshot()))

    def test_slow_xinference_reports_progress_until_probe_succeeds(self):
        app = App(self.root)
        jid = app.store.create_job('backend_start', {'backend':'xinference'})
        job = app.store.claim()
        with ExitStack() as stack:
            stack.enter_context(patch.object(app.services, 'start'))
            stack.enter_context(patch.object(app.services, 'status', return_value={'managed':True}))
            stack.enter_context(patch.object(app, 'check_backend', side_effect=[
                {'online':False}, {'online':False}, {'online':True}]))
            stack.enter_context(patch('app.time.monotonic', side_effect=[0, 130, 130, 140]))
            stack.enter_context(patch.object(app.stop, 'wait', return_value=False))
            self.assertTrue(app.execute(job)['online'])
        record = next(j for j in app.store.jobs() if j['id'] == jid)
        self.assertIn('130 秒', record['message'])

    def test_stop_checks_work_before_signalling(self):
        app = App(self.root)
        job = {'kind':'backend_stop', 'payload':{'backend':'comfyui'}}
        cases = (
            ('active_work', {'online': True, 'running': 1}, None),
            ('loaded_model', {'online': True, 'managed_models': [{'id': 'suite'}]}, None),
            ('unresponsive_service', {'online': False}, {'phase': 'running'}),
        )
        for name, backend, service in cases:
            with self.subTest(scenario=name), ExitStack() as stack:
                stack.enter_context(patch.object(app, 'check_backend', return_value=backend))
                if service is not None:
                    stack.enter_context(patch.object(app.services, 'status', return_value=service))
                stop = stack.enter_context(patch.object(app.services, 'stop'))
                with self.assertRaises(ValueError):
                    app.execute(job)
                stop.assert_not_called()

    @unittest.skipUnless(os.name == 'nt', 'Windows Job Object integration')
    def test_guardian_stop_reaps_grandchildren(self):
        workspace = Path(__file__).resolve().parents[2]
        shutil.copytree(workspace/'tools/python', self.root/'tools/python')
        shutil.copytree(workspace/'tools/python', self.root/'tools/backends/comfyui/env')
        (self.root/'manager').mkdir()
        for name in ['services.py','core.py','model_suites.py','model_roots.py']:
            shutil.copy2(workspace/'manager'/name, self.root/'manager'/name)
        # Real processes, without binding a backend port or loading any model.
        marker = self.root/'data/descendants.json'
        script = (
            'import json,subprocess,sys,time,os\n'
            'p=subprocess.Popen([sys.executable,"-c","import time;time.sleep(120)"])\n'
            f'open({str(marker)!r},"w").write(json.dumps([os.getpid(),p.pid]))\n'
            'time.sleep(120)\n'
        )
        (self.root/'tools/backends/comfyui/launch.py').write_text(script)
        atomic_json(self.root/'configs/backends.json', {'comfyui':{'ready':True,'version':'test'}})
        descendants = []
        try:
            self.services.start('comfyui')
            deadline = time.monotonic()+10
            while not marker.exists() and time.monotonic()<deadline: time.sleep(.1)
            import json
            descendants = json.loads(marker.read_text())
            self.assertTrue(all(process_stamp(pid) for pid in descendants))
            self.services.stop('comfyui')
            deadline = time.monotonic()+10
            while any(process_stamp(pid) for pid in descendants) and time.monotonic()<deadline: time.sleep(.1)
            self.assertFalse(any(process_stamp(pid) for pid in descendants))
        finally:
            if self.services.status('comfyui')['managed']: self.services.stop('comfyui')
