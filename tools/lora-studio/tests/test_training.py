import os
import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

# Ensure lora-studio package is on sys.path
import sys
sys.path.append(str(Path(__file__).resolve().parents[2] / 'tools' / 'lora-studio'))
import training
import importlib
training = importlib.reload(training)

class TrainingValidationTests(unittest.TestCase):
    def setUp(self):
        # temporary workspace
        self.temp_dir = Path(tempfile.mkdtemp())
        os.environ['LORA_STUDIO_WORKSPACE'] = str(self.temp_dir)
        # minimal required fields
        self.base_cfg = {
            'model_path': str(self.temp_dir / 'shared' / 'model'),
            'train_file': str(self.temp_dir / 'train.jsonl'),
            'output_dir': str(self.temp_dir / 'shared' / 'loras' / 'run'),
        }
        # create dummy model dir and train file
        (self.temp_dir / 'shared' / 'model').mkdir(parents=True)
        (self.temp_dir / 'train.jsonl').write_text('{"instruction":"test","output":"ok"}\n', encoding='utf-8')

    def tearDown(self):

        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_nan_learning_rate(self):
        cfg = self.base_cfg.copy()
        cfg.update({'learning_rate': float('nan'), 'lora_r': 8, 'lora_alpha': 16, 'epochs': 1, 'batch_size':1, 'gradient_accumulation':1, 'max_length':16, 'precision':'fp16'})
        with self.assertRaises(ValueError) as ctx:
            training.validate_config(cfg)
        self.assertIn('learning_rate', str(ctx.exception))

    def test_bool_rank(self):
        cfg = self.base_cfg.copy()
        cfg.update({'lora_r': True, 'lora_alpha': 16, 'learning_rate': 1e-4, 'epochs': 1, 'batch_size':1, 'gradient_accumulation':1, 'max_length':16, 'precision':'fp16'})
        with self.assertRaises(ValueError) as ctx:
            training.validate_config(cfg)
        self.assertIn('lora_r must be an integer', str(ctx.exception))

    def test_float_rank_rejected(self):
        cfg = self.base_cfg.copy()
        cfg.update({'lora_r': 1.5, 'lora_alpha': 16, 'learning_rate': 1e-4, 'epochs': 1, 'batch_size':1, 'gradient_accumulation':1, 'max_length':16, 'precision':'fp16'})
        with self.assertRaises(ValueError) as ctx:
            training.validate_config(cfg)
        self.assertIn('lora_r must be an integer', str(ctx.exception))

    def test_epochs_float_allowed(self):
        cfg = self.base_cfg.copy()
        cfg.update({'lora_r': 8, 'lora_alpha': 16, 'learning_rate': 1e-4, 'epochs': 1.5, 'batch_size':1, 'gradient_accumulation':1, 'max_length':16, 'precision':'fp16'})
        # should not raise
        result = training.validate_config(cfg)
        self.assertIn('epochs', result)
        self.assertEqual(result['epochs'], 1.5)

    def test_target_modules_parsing(self):
        cfg = self.base_cfg.copy()
        cfg.update({'lora_r': 8, 'lora_alpha': 16, 'learning_rate': 1e-4, 'epochs': 1, 'batch_size':1, 'gradient_accumulation':1, 'max_length':16, 'precision':'fp16', 'target_modules': 'q_proj, k_proj'})
        result = training.validate_config(cfg)
        self.assertEqual(result['target_modules'], ['q_proj', 'k_proj'])

    def test_invalid_dataset_output_missing(self):
        # create jsonl with missing output
        bad_path = self.temp_dir / 'bad.jsonl'
        bad_path.write_text('{"instruction":"test"}\n', encoding='utf-8')
        result = training.validate_dataset(bad_path)
        self.assertFalse(result['valid'])
        self.assertIn(1, result['errors'])

    def test_invalid_dataset_empty_output(self):
        bad_path = self.temp_dir / 'bad2.jsonl'
        bad_path.write_text('{"instruction":"test","output":"   "}\n', encoding='utf-8')
        result = training.validate_dataset(bad_path)
        self.assertFalse(result['valid'])
        self.assertIn(1, result['errors'])

    def test_valid_dataset_messages(self):
        good_path = self.temp_dir / 'msg.jsonl'
        good_path.write_text('{"messages":[{"role":"user","content":"hi"},{"role":"assistant","content":"hello"}]}\n', encoding='utf-8')
        result = training.validate_dataset(good_path)
        self.assertTrue(result['valid'])

    def test_inspect_model_causal(self):
        model_dir = self.temp_dir / 'shared' / 'model_causal'
        model_dir.mkdir(parents=True)
        # config with architecture
        (model_dir / 'config.json').write_text(json.dumps({"architectures": ["LlamaForCausalLM"]}), encoding='utf-8')
        # tokenizer file
        (model_dir / 'tokenizer.json').write_text('{}', encoding='utf-8')
        # safetensors file
        (model_dir / 'model.safetensors').write_text('', encoding='utf-8')
        info = training.inspect_model(str(model_dir))
        self.assertEqual(info['type'], 'causal_lm')

    def test_inspect_model_non_causal(self):
        model_dir = self.temp_dir / 'shared' / 'model_noncausal'
        model_dir.mkdir(parents=True)
        (model_dir / 'config.json').write_text(json.dumps({"architectures": ["BertModel"]}), encoding='utf-8')
        (model_dir / 'tokenizer.json').write_text('{}', encoding='utf-8')
        (model_dir / 'model.safetensors').write_text('', encoding='utf-8')
        with self.assertRaises(ValueError) as ctx:
            training.inspect_model(str(model_dir))
        self.assertIn('Only causal LM models are supported', str(ctx.exception))

    def test_inspect_environment_missing_python(self):
        result = training.inspect_environment(python_exe=str(self.temp_dir / 'nope' / 'python.exe'))
        self.assertFalse(result['ready'])
        self.assertIn('error', result)

if __name__ == '__main__':
    unittest.main()
