import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import adapters
from app import App
from core import hash_model, scan
from fixtures import write_qwen_suite
from model_roots import model_path
from vllm_backend import manifest


class ModelRootTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.root = self.base/'desk'
        self.extra = self.base/'模型 library'
        self.extra.mkdir()
        self.app = App(self.root)

    def save(self, *paths):
        self.app.save_settings({'extra_model_roots': list(map(str, paths))})

    def finish_scan(self):
        job = self.app.store.claim()
        self.assertEqual(job['kind'], 'scan')
        result = self.app.execute(job)
        self.app.store.update_job(job['id'], 'succeeded', result=result)
        return result

    def weight(self, directory, name='llm/demo/model.gguf'):
        file = directory/name
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(b'fixture')
        return file

    def test_stable_identity_hash_category_restart_and_removal(self):
        self.weight(self.root/'shared')
        original = scan(self.root)[0][0]['id']
        file = self.weight(self.extra)
        other = self.base/'other'
        self.weight(other/'shared')
        self.save(self.extra, other)
        self.assertEqual(self.finish_scan(), {'found': 3, 'warnings': []})
        models = self.app.snapshot()['models']
        self.assertEqual({m['directory_category'] for m in models}, {'llm'})
        self.assertEqual(len({m['id'] for m in models}), 3)
        self.assertIn(original, {m['id'] for m in models})
        external = next(m for m in models if m['path'] == str(file))
        self.assertIn(str(file), hash_model(self.root, external))
        with self.assertRaisesRegex(ValueError, '不支持删除'):
            self.app.preview_delete(external['id'])
        self.app = App(self.root)
        self.app.save_settings({'refresh_seconds': 3})
        self.assertEqual(self.app.config['extra_model_roots'], [str(self.extra), str(other)])
        self.assertEqual({m['id'] for m in scan(self.root)[0]}, {m['id'] for m in models})
        self.save(other)
        self.assertTrue(file.exists())
        with self.assertRaises(ValueError):
            hash_model(self.root, external)
        self.finish_scan()
        self.assertEqual(len(self.app.store.models()), 2)
        self.assertFalse(any(m['missing'] for m in self.app.store.models()))

    def test_validation_is_atomic(self):
        self.save(self.extra)
        self.finish_scan()
        file = self.weight(self.extra)
        for paths in ('wrong', [None], [' '], ['relative'], [str(file)], [str(self.root/'shared')],
                      [str(self.base)], [str(self.extra), str(file.parent)],
                      [str(self.extra), str(self.extra)+'/'], [str(self.base/'missing')],
                      [r'\\server\share\models']):
            with self.subTest(paths=paths), self.assertRaises(ValueError):
                self.app.save_settings({'extra_model_roots': paths})
        self.assertEqual(json.loads(self.app.config_path.read_text('utf-8'))['extra_model_roots'], [str(self.extra)])
        self.assertIsNone(self.app.store.claim())
        with patch.object(Path, 'is_junction', return_value=True), self.assertRaises(ValueError):
            model_path(self.root, file)
        with self.assertRaises(ValueError):
            model_path(self.root, self.extra/'..'/'outside.gguf')

    def test_missing_drive_recovers_and_does_not_block_settings(self):
        self.weight(self.extra)
        self.save(self.extra)
        self.finish_scan()
        offline = self.base/'detached'
        self.extra.rename(offline)
        self.save(self.extra)
        self.assertTrue(self.app.snapshot()['models'][0]['missing'])
        self.assertTrue(self.app.rescan()[1])
        self.assertTrue(self.app.store.models()[0]['missing'])
        offline.rename(self.extra)
        self.app.rescan()
        self.assertFalse(self.app.store.models()[0]['missing'])

    def test_launch_profile_manifest_and_busy_guard(self):
        file = self.weight(self.extra, 'llm/demo/model.safetensors')
        (file.parent/'config.json').write_text('{"model_type":"qwen"}')
        self.save(self.extra)
        self.finish_scan()
        model, = self.app.store.models()
        profile = self.app.prepare_profile(model['id'], {'uid':'fixture', 'parameters': {
            'model_type':'LLM', 'model_name':'qwen3.6', 'model_engine':'Transformers'}})
        payload = adapters.launch_payload(profile, self.root/model['path'])
        self.assertEqual(payload['model_path'], str(file.parent))
        self.assertEqual(manifest(self.root, model)[0], file.parent)
        self.app.enqueue('hash', {'model_id': model['id']})
        with self.assertRaisesRegex(ValueError, '正在使用'):
            self.save()

    def test_suites_are_isolated_and_delete_scan_stays_local(self):
        write_qwen_suite(self.root)
        write_qwen_suite(self.extra)
        (self.extra/'shared/image/vae/qwen_image_2.1_vae_bf16.safetensors').unlink()
        self.save(self.extra/'shared')
        self.finish_scan()
        models = self.app.snapshot()['models']
        self.assertEqual(len(models), 2)
        self.assertEqual({m['directory_category'] for m in models}, {'image'})
        self.assertEqual({m['complete'] for m in models}, {True, False})
        local, = scan(self.root, shared_only=True)[0]
        self.assertTrue(local['complete'])
        self.assertNotIn('model_root', local)

    def test_removed_root_cannot_return_from_an_older_scan(self):
        self.weight(self.extra)
        self.save(self.extra)
        self.finish_scan()
        old = scan(self.root)
        def change_settings(*args, **kwargs):
            self.save()
            return old
        with patch('app.scan', side_effect=change_settings):
            self.app.rescan()
        self.assertEqual(self.app.store.models(), [])

    def test_stale_settings_cannot_remove_another_clients_folder(self):
        self.save(self.extra)
        with self.assertRaisesRegex(ValueError, '其他窗口'):
            self.app.save_settings({'previous_model_roots': [], 'extra_model_roots': []})
        self.assertEqual(self.app.config['extra_model_roots'], [str(self.extra)])
