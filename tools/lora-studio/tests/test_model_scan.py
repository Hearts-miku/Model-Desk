import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.append(str(Path(__file__).resolve().parents[1]))
import training


class ModelScanTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.env = patch.dict(os.environ, {'LORA_STUDIO_WORKSPACE': str(self.root)})
        self.env.start()
        self.addCleanup(self.env.stop)
        self.input = self.root / 'tools/lora-studio/input-models'
        self.input.mkdir(parents=True)

    def model(self, path):
        path.mkdir(parents=True)
        (path / 'config.json').write_text(json.dumps({'architectures': ['LlamaForCausalLM']}))
        (path / 'tokenizer.json').write_text('{}')
        (path / 'model.safetensors').write_bytes(b'fixture')
        return path

    def test_default_root_excludes_shared_and_finds_nested_models(self):
        expected = self.model(self.input / 'publisher/model')
        self.model(self.root / 'shared/llm/other')
        self.model(self.input / '.cache/hidden')
        (self.input / 'empty').mkdir()
        found = training.scan_models()
        self.assertEqual([Path(m['path']) for m in found], [expected])
        self.assertTrue(found[0]['supported'])

    def test_selected_shared_subdirectory_is_isolated(self):
        selected = self.root / 'shared/llm/group'
        expected = self.model(selected / 'model')
        self.model(self.root / 'shared/llm/other')
        self.assertEqual([Path(m['path']) for m in training.scan_models(str(selected))], [expected])
        info = training.inspect_selected_model({'model_input_dir': str(selected), 'model_path': str(expected)})
        self.assertEqual(Path(info['model_path']), expected)

    def test_model_root_itself_can_be_scanned(self):
        model = self.model(self.input / 'model')
        self.assertEqual(len(training.scan_models(str(model))), 1)

    def test_default_selection_rejects_other_legal_root(self):
        outside = self.model(self.root / 'shared/model')
        with self.assertRaisesRegex(ValueError, 'outside selected'):
            training.inspect_selected_model({'model_path': str(outside)})

    def test_selection_rechecked_after_model_removed(self):
        model = self.model(self.input / 'model')
        self.assertTrue(training.scan_models()[0]['supported'])
        (model / 'model.safetensors').unlink()
        self.assertFalse(training.scan_models()[0]['supported'])
        with self.assertRaisesRegex(ValueError, 'No .safetensors'):
            training.inspect_selected_model({'model_path': str(model)})

    def test_bad_root_and_empty_directory(self):
        self.assertEqual(training.scan_models(), [])
        for value in ('', str(self.root / 'other'), str(self.input / 'missing'), 42):
            with self.subTest(value=value), self.assertRaises(ValueError):
                training.scan_models(value)

    def test_unsupported_model_retains_reason(self):
        bad = self.model(self.input / 'bad')
        (bad / 'weights.gguf').write_bytes(b'fixture')
        item = training.scan_models()[0]
        self.assertFalse(item['supported'])
        self.assertIn('GGUF', item['reason'])

    def test_symlink_not_scanned_or_accepted(self):
        target = self.model(self.root / 'shared/real')
        link = self.input / 'linked'
        try:
            link.symlink_to(target, target_is_directory=True)
        except OSError as error:
            self.skipTest(str(error))
        self.assertEqual(training.scan_models(), [])
        with self.assertRaisesRegex(ValueError, 'symlink or junction'):
            training.inspect_selected_model({'model_path': str(link)})


if __name__ == '__main__':
    unittest.main()
