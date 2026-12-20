import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app import App
from core import scan
from fixtures import write_qwen_suite
from model_delete import deletion_plan, safe_path


class DeleteTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.path = self.root/'shared/llm/test'
        self.path.mkdir(parents=True)
        (self.path/'model.safetensors').write_bytes(b'weight')
        (self.path/'config.json').write_text('{}')
        self.app = App(self.root)
        self.app.store.replace_inventory(scan(self.root)[0])
        self.model = self.app.store.models()[0]
        self.app.config['profiles'][self.model['id']] = {'uid':'test-model'}
        self.probe = patch.object(self.app, 'check_backend', return_value={'online':True, 'models':[]})
        self.probe.start()

    def tearDown(self):
        self.probe.stop()
        self.tmp.cleanup()

    def payload(self, plan):
        return dict(model_id=plan['model_id'], confirmation_name=plan['name'],
                    confirmation_token=plan['confirmation_token'])

    def test_confirm_delete_and_rescan_no_ghost(self):
        plan = self.app.preview_delete(self.model['id'])
        self.assertEqual(len(plan['files']), 2)
        self.assertTrue(self.path.exists())
        self.app.delete_model(self.payload(plan))
        self.assertFalse(self.path.exists())
        self.assertNotIn(self.model['id'], self.app.config['profiles'])
        self.app.store.replace_inventory(scan(self.root)[0])
        self.assertEqual(self.app.store.models(), [])
        self.assertEqual(self.app.store.jobs()[0]['state'], 'succeeded')
        with self.assertRaises(ValueError):
            self.app.delete_model(self.payload(plan))

    def test_wrong_name_token_model_and_expiry_leave_files(self):
        plan = self.app.preview_delete(self.model['id'])
        for changes in ({'confirmation_name':'wrong'}, {'model_id':'wrong'}, {'confirmation_token':'wrong'}):
            with self.assertRaises(ValueError):
                self.app.delete_model({**self.payload(plan), **changes})
        self.app.delete_previews[plan['confirmation_token']] = (0, plan)
        with self.assertRaises(ValueError):
            self.app.delete_model(self.payload(plan))
        self.assertTrue((self.path/'model.safetensors').exists())

    def test_changed_files_or_new_files_require_new_confirmation(self):
        for filename in ('model.safetensors', 'new.txt'):
            plan = self.app.preview_delete(self.model['id'])
            (self.path/filename).write_bytes(b'changed')
            with self.assertRaisesRegex(ValueError, '变化'):
                self.app.delete_model(self.payload(plan))
        self.assertTrue(self.path.exists())

    def test_running_and_queued_jobs_block_preview_and_commit(self):
        plan = self.app.preview_delete(self.model['id'])
        self.app.check_backend.return_value = {'online':True, 'models':[{'id':'test-model'}]}
        with self.assertRaisesRegex(ValueError, '运行'):
            self.app.delete_model(self.payload(plan))
        self.app.check_backend.return_value = {'online':True, 'models':[]}
        jid = self.app.enqueue('scan', {})
        with self.assertRaisesRegex(ValueError, '未完成任务'):
            self.app.preview_delete(self.model['id'])
        with self.assertRaisesRegex(ValueError, '未完成任务'):
            self.app.delete_model(self.payload(plan))
        self.app.store.cancel(jid)

    def test_backend_unreachable_vs_stopped(self):
        self.app.check_backend.return_value = {'online':False, 'service':{'managed':True}}
        with self.assertRaisesRegex(ValueError, '状态无法确认'):
            self.app.preview_delete(self.model['id'])
        self.app.check_backend.return_value = {'online':False}
        with patch('model_delete.socket.create_connection', side_effect=TimeoutError):
            with self.assertRaisesRegex(ValueError, '无法确认'):
                self.app.preview_delete(self.model['id'])
        with patch('model_delete.socket.create_connection', side_effect=ConnectionRefusedError):
            self.app.preview_delete(self.model['id'])

    def test_shared_components_retained(self):
        write_qwen_suite(self.root)
        write_qwen_suite(self.root, turbo=True)
        self.app.store.replace_inventory(scan(self.root)[0])
        model = next(m for m in self.app.store.models() if m['name'] == 'Qwen-Image-2.1')
        self.app.check_backend.return_value = {'online':True, 'model_control':True, 'managed_models':[]}
        plan = self.app.preview_delete(model['id'])
        self.assertEqual(len(plan['files']), 1)
        self.assertEqual(len(plan['retained']), 2)
        self.app.delete_model(self.payload(plan))
        self.assertTrue(all((self.root/p).exists() for p in plan['retained']))
        turbo = next(m for m in self.app.store.models() if m['name'] == 'Qwen-Image-2.1-Turbo')
        self.assertTrue(turbo['complete'])

    def test_windows_delayed_connection_refusal_allows_comfy_preview(self):
        write_qwen_suite(self.root)
        self.app.store.replace_inventory(scan(self.root)[0])
        model = next(m for m in self.app.store.models() if m['backend'] == 'comfyui')
        self.app.check_backend.return_value = {'online':False, 'service':{'managed':False}}
        def windows_refusal(address, timeout):
            # Observed Windows behavior: the closed loopback port rejects at
            # 2.03s, after the old 2s timeout, before the normal adapter timeout.
            if timeout < 2.03:
                raise TimeoutError('timed out')
            raise ConnectionRefusedError(10061, 'Connection refused')
        with patch('model_delete.socket.create_connection', side_effect=windows_refusal):
            plan = self.app.preview_delete(model['id'])
        self.assertEqual(len(plan['files']), 3)
        self.assertTrue(all((self.root/f['path']).is_file() for f in plan['files']))

    def test_gguf_does_not_delete_sibling_or_config(self):
        (self.path/'first.gguf').write_bytes(b'a')
        (self.path/'second.gguf').write_bytes(b'b')
        model = next(m for m in scan(self.root)[0] if m['name'] == 'first')
        plan = deletion_plan(self.root, model)
        self.assertEqual([Path(f['path']).name for f in plan['files']], ['first.gguf'])
        self.assertEqual(plan['directories'], [])

    def test_deletion_scans_only_shared_with_original_model_ids(self):
        with patch('model_delete.scan', wraps=scan) as scanner:
            plan = deletion_plan(self.root, self.model)
        scanner.assert_called_once_with(self.root, shared_only=True)
        self.assertEqual(plan['model_id'], self.model['id'])

    def test_path_escape_and_junction_rejected(self):
        for path in ('shared', 'configs/manager.json', '../outside', str(self.root.parent/'outside')):
            with self.assertRaises(ValueError):
                safe_path(self.root, path)
        with patch.object(Path, 'is_junction', return_value=True):
            with self.assertRaisesRegex(ValueError, '联接'):
                deletion_plan(self.root, self.model)

    def test_new_shared_reference_invalidates_preview(self):
        write_qwen_suite(self.root)
        self.app.store.replace_inventory(scan(self.root)[0])
        model = next(m for m in self.app.store.models() if m['name'] == 'Qwen-Image-2.1')
        self.app.check_backend.return_value = {'online':True, 'model_control':True, 'managed_models':[]}
        plan = self.app.preview_delete(model['id'])
        write_qwen_suite(self.root, turbo=True)
        with self.assertRaisesRegex(ValueError, '变化'):
            self.app.delete_model(self.payload(plan))


if __name__ == '__main__':
    unittest.main()
