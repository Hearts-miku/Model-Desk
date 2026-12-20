from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core import scan, Store, VOICE_COMPONENTS, VOICE_DIR


class VoiceDesignTests(unittest.TestCase):
    def test_scan_replaces_components_and_detects_missing_support_file(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            base = root / VOICE_DIR
            (base / "embeddings").mkdir(parents=True)
            for name in [*VOICE_COMPONENTS, "tokenizer.json", "embeddings/text_embedding_projected.npy",
                         "embeddings/proj_weight.npy", "embeddings/proj_bias.npy",
                         *(f"embeddings/codec_embedding_{i}.npy" for i in range(16))]:
                (base / name).write_bytes(b"x")
            models, warnings = scan(root)
            self.assertFalse(warnings)
            suite, = models
            self.assertTrue(suite["complete"])
            self.assertEqual(len(suite["components"]), 3)
            store = Store(root / "inventory.db")
            for i, component in enumerate(suite["components"]):
                store.save_model(dict(suite, id=str(i), files=[{"path":component["path"]}]))
            store.replace_inventory(models)
            self.assertEqual([m["id"] for m in store.models()], [suite["id"]])
            (base / "embeddings/codec_embedding_1.npy").unlink()
            (base / "unrelated.gguf").write_bytes(b"x")
            models, _ = scan(root)
            current = next(m for m in models if m["id"] == suite["id"])
            self.assertFalse(current["complete"])
            self.assertIn("embeddings/codec_embedding_1.npy", current["missing_files"])
            self.assertEqual(len(models), 2)
