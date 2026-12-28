from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch, Mock

from app import App
from core import scan
from fixtures import write_qwen_suite
from model_control import comfy_prompt, run_comfy, runtime_status


class ComfyControlTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        write_qwen_suite(self.root, body=b'fixture')
        self.model = scan(self.root)[0][0]
        self.before = {'model_control': True, 'running': 0, 'pending': 0, 'managed_models': []}

    def tearDown(self):
        self.tmp.cleanup()

    def test_preload_graph_uses_all_components_without_generating(self):
        prompt = comfy_prompt(self.model)
        self.assertEqual({n['class_type'] for n in prompt.values()}, {'UNETLoader', 'CLIPLoader', 'VAELoader', 'ModelDeskPreload'})
        self.assertEqual(prompt['desk_clip']['inputs']['type'], 'qwen_image')
        self.assertEqual(comfy_prompt(self.model, True)['desk_stop']['inputs']['suite_id'], self.model['id'])

    def test_release_only_for_resident_gpu_and_idle_queue(self):
        for size, busy, visible, enabled in [(0,0,False,False),(1,0,True,True),(100,1,True,False)]:
            backend = dict(self.before, online=True, pending=busy,
                           managed_models=[{'id':self.model['id'], 'gpu_bytes':size}])
            r = runtime_status(self.model, {'comfyui':backend}, {}, [])
            self.assertFalse(r['can_start'])
            self.assertEqual((r['show_release'], r['can_stop']), (visible, enabled))

    def test_busy_queue_blocks_before_mutation(self):
        self.before['running'] = 1
        with patch('adapters.probe', return_value=self.before), patch('adapters.request') as request:
            with self.assertRaisesRegex(ValueError, '排队'):
                run_comfy('http://127.0.0.1:8188', self.model, threading.Event(), self.root)
            request.assert_not_called()

    def test_resolved_path_mismatch_blocks_loading(self):
        with patch('adapters.probe', return_value=self.before), patch('adapters.request', return_value={}):
            with self.assertRaisesRegex(ValueError, '路径'):
                run_comfy('http://127.0.0.1:8188', self.model, threading.Event(), self.root)

    def test_completion_requires_registry_confirmation(self):
        def request(endpoint, path, *args, **kwargs):
            if path == '/modeldesk/files':
                return {Path(c['path']).parent.name: {Path(c['path']).name: str(self.root/c['path'])} for c in self.model['components']}
            if path == '/object_info': return {n['class_type']: {} for n in comfy_prompt(self.model).values()}
            if path == '/prompt': return {'prompt_id': 'test'}
            if path == '/history/test': return {'test': {'status': {'completed': True, 'status_str': 'success'}}}
            if path == '/modeldesk/models': return {'models': []}
            self.fail(path)
        with patch('adapters.probe', return_value=self.before), patch('adapters.request', side_effect=request):
            with self.assertRaisesRegex(RuntimeError, '不一致'):
                run_comfy('http://127.0.0.1:8188', self.model, threading.Event(), self.root)

    def test_ui_pending_and_external_models_are_not_reported_as_started(self):
        backends = {'comfyui': {'online': True, **self.before}}
        status = runtime_status(self.model, backends, {}, [])
        self.assertEqual(status['state'], 'stopped'); self.assertFalse(status['can_stop'])
        job = {'kind':'model_start', 'payload':{'model_id':self.model['id']}, 'state':'running', 'message':''}
        status = runtime_status(self.model, backends, {}, [job])
        self.assertEqual(status['state'], 'starting'); self.assertFalse(status['can_start'])

    def test_transient_history_timeout_does_not_report_false_failure(self):
        self.before['managed_models'] = [{'id': self.model['id'], 'gpu_bytes': 1024}]
        responses = iter([{'prompt_id':'test'}, TimeoutError(),
                          {'test':{'status':{'completed':True}}}, {'models':[]}])
        def request(*args, **kwargs):
            response = next(responses)
            if isinstance(response, Exception): raise response
            return response
        with patch('adapters.probe', return_value=self.before), patch('adapters.request', side_effect=request):
            result = run_comfy('http://127.0.0.1:8188', self.model,
                               Mock(wait=Mock(return_value=False)), self.root, stopping=True)
        self.assertTrue(result['verified']); self.assertFalse(result['started'])

    def test_missing_and_changed_files_block_start(self):
        app = App(self.root); app.store.replace_inventory([self.model])
        (self.root/self.model['files'][0]['path']).write_bytes(b'changed')
        with self.assertRaisesRegex(ValueError, '变化'):
            app.execute({'id':'test', 'kind':'model_start', 'payload':{'model_id':self.model['id']}})
