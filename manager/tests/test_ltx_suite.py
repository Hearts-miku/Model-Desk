import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core import scan


class LtxSuiteTests(unittest.TestCase):
    def test_cross_category_components_and_missing_dependency(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            paths = [
                'video/diffusion_models/ltx-2.5-22b-distilled-transformer-bf16.safetensors',
                'video/text_encoders/gemma4-12b-with-proj-ltx-2.5-bf16.safetensors',
                'image/vae/ltx-2.5-video-vae-bf16.safetensors',
                'image/vae/ltx-2.5-audio-vae-bf16.safetensors',
                'video/latent_upscale_models/ltx-2.5-latent-spatial-upscaler-x2-bf16-1.0.safetensors',
            ]
            for relative in paths:
                p = root/'shared'/relative
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_bytes(b'weights')
            models, _ = scan(root)
            self.assertEqual(len(models), 1)
            suite = models[0]
            self.assertTrue(suite['complete'])
            self.assertEqual(suite['type'], 'video')
            self.assertEqual(len(suite['components']), 5)
            self.assertEqual(suite['bytes'], 35)
            union = root/'shared/video/loras/ltx-2.3-22b-ic-lora-union-control-ref0.5.safetensors'
            union.parent.mkdir()
            union.write_bytes(b'lora')
            grouped, _ = scan(root)
            self.assertEqual(len(grouped), 1)
            self.assertEqual(grouped[0]['id'], suite['id'])
            self.assertEqual(grouped[0]['bytes'], 39)
            self.assertEqual(grouped[0]['components'][-1]['name'], union.name)
            (root/'shared'/paths[3]).unlink()
            missing = scan(root)[0][0]
            self.assertEqual(missing['id'], suite['id'])
            self.assertFalse(missing['complete'])
            self.assertTrue(missing['components'][3]['missing'])

