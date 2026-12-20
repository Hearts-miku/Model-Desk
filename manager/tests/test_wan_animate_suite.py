import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core import Store, scan
from model_suites import inventory_summary


class WanAnimateSuiteTests(unittest.TestCase):
    paths = (
        'video/diffusion_models/Wan2_2-Animate-14B_fp8_e4m3fn_scaled_KJ.safetensors',
        'video/text_encoders/umt5_xxl_fp8_e4m3fn_scaled.safetensors',
        'vision/clip_vision/clip_vision_h.safetensors',
        'image/vae/wan_2.1_vae.safetensors',
        'video/loras/lightx2v_I2V_14B_480p_cfg_step_distill_rank64_bf16.safetensors',
        'vision/detection/PekingU--rtdetr_v2_r50vd/model.safetensors',
        'vision/detection/vitposepp-b-wholebody.safetensors',
    )

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.files = [self.root/'shared'/p for p in self.paths]
        for i, p in enumerate(self.files, 1):
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(b'x' * i)

    def test_migrate_loose_files_and_preserve_unrelated_weights(self):
        other = self.files[-1].with_name('other.safetensors')
        other.write_bytes(b'other')
        store = Store(self.root/'inventory.db')
        with patch('core.group_comfy_suites', side_effect=lambda models: models):
            old = scan(self.root)[0]
        self.assertEqual(len(old), len(self.paths) + 1)
        store.replace_inventory(old)
        for _ in range(2):
            store.replace_inventory(scan(self.root)[0])
            models = store.models()
            self.assertEqual(len(models), 2)
            self.assertEqual(inventory_summary(models)['bytes'], inventory_summary(old)['bytes'])
            suite, = [m for m in models if m['name'] == 'Wan2.2-Animate-14B']
            self.assertTrue(suite['complete'])
            self.assertEqual((suite['type'], suite['backend'], suite['bytes']), ('video', 'comfyui', 28))
            self.assertEqual(suite['quantization'], 'FP8 E4M3FN Scaled')
            self.assertEqual([c['name'] for c in suite['components']], [p.name for p in self.files])

    def test_upgrade_existing_five_file_suite_without_duplicate_cards(self):
        store = Store(self.root/'inventory.db')
        current, = scan(self.root)[0]
        previous = dict(current, files=current['files'][:5], components=current['components'][:5],
                        bytes=15, signature='old-five', sha256={'old': 'stale'})
        store.save_model(previous)
        extra = self.files[-1].with_name('another-detector.safetensors')
        extra.write_bytes(b'other')
        store.replace_inventory(scan(self.root)[0])
        models = store.models()
        self.assertEqual(len(models), 2)
        suite, = [m for m in models if m['id'] == previous['id']]
        self.assertEqual(len(suite['components']), 7)
        self.assertNotIn('sha256', suite)
        self.assertTrue(all(not m['missing'] for m in models))

    def test_missing_dependency_preserves_suite_id(self):
        suite, = scan(self.root)[0]
        for p in self.files[1:]:
            with self.subTest(file=p.name):
                data = p.read_bytes()
                p.unlink()
                incomplete, = scan(self.root)[0]
                self.assertEqual(incomplete['id'], suite['id'])
                self.assertFalse(incomplete['complete'])
                self.assertEqual([c['name'] for c in incomplete['components'] if c['missing']], [p.name])
                p.write_bytes(data)
