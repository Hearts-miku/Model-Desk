import os, sys, json, unittest, tempfile, shutil, pathlib
import types
torch = types.SimpleNamespace(float16='float16', float32='float32', bfloat16='bfloat16')
from unittest import mock

# Prepare dummy modules
class DummyTokenizer:
    def __init__(self, *args, **kwargs):
        self.pad_token_id = 0
        self.eos_token_id = 1
        self.pad_token = '<pad>'
        self.eos_token = '<eos>'
    def __call__(self, text, add_special_tokens=False):
        ids = []
        while text:
            if text.startswith(self.eos_token):
                ids.append(self.eos_token_id)
                text = text[len(self.eos_token):]
            else:
                ids.append(ord(text[0]) + 10)
                text = text[1:]
        return {'input_ids': ids}
    def save_pretrained(self, path):
        self.saved_path = path

class DummyModel:
    def __init__(self):
        self.saved_path = None
        self.config = types.SimpleNamespace(use_cache=True)
    def save_pretrained(self, path):
        self.saved_path = path

class DummyTrainer:
    def __init__(self, *args, **kwargs):
        self.called = False
    def train(self):
        self.called = True

class DummyLoraConfig:
    def __init__(self, *args, **kwargs):
        pass

def dummy_get_peft_model(model, cfg):
    return model

# Mock modules
mock_modules = {
    'torch': mock.MagicMock(),
    'transformers': mock.MagicMock(),
    'peft': mock.MagicMock(),
}
captured_tokenizer_instance = None
def capture_tokenizer(*a, **k):
    global captured_tokenizer_instance
    captured_tokenizer_instance = DummyTokenizer()
    return captured_tokenizer_instance
mock_modules['transformers'].AutoTokenizer.from_pretrained = capture_tokenizer
captured_model_kwargs = {}
captured_model_instance = None
def capture_model(*a, **k):
    global captured_model_instance
    captured_model_kwargs.update(k)
    captured_model_instance = DummyModel()
    return captured_model_instance
mock_modules['transformers'].AutoModelForCausalLM.from_pretrained = capture_model
mock_modules['transformers'].TrainingArguments = lambda *a, **k: mock.MagicMock()
# Capture Trainer instance
created_trainer = None
def capture_trainer(*a, **k):
    global created_trainer
    created_trainer = DummyTrainer()
    return created_trainer
mock_modules['transformers'].Trainer = capture_trainer
mock_modules['peft'].LoraConfig = DummyLoraConfig
mock_modules['peft'].get_peft_model = dummy_get_peft_model

class WorkerTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # patch sys.modules
        cls.module_patcher = mock.patch.dict('sys.modules', mock_modules)
        cls.module_patcher.start()
        global torch
        torch = mock_modules['torch']
        # create temporary workspace structure
        cls.temp_dir = pathlib.Path(tempfile.mkdtemp())
        # shared/loras output dir will be under this workspace
        (cls.temp_dir / 'shared' / 'loras').mkdir(parents=True)
        # dummy model directory with required files
        cls.model_dir = cls.temp_dir / 'shared' / 'llm' / 'dummy_model'
        cls.model_dir.mkdir(parents=True)
        (cls.model_dir / 'config.json').write_text(json.dumps({"model_type": "causal"}), encoding='utf-8')
        (cls.model_dir / 'tokenizer_config.json').write_text(json.dumps({}), encoding='utf-8')
        # create empty .safetensors file to satisfy model inspection
        (cls.model_dir / 'model.safetensors').write_bytes(b'')
        # sample jsonl file
        cls.sample_jsonl = cls.temp_dir / 'sample.jsonl'
        cls.sample_jsonl.write_text('{"instruction":"test","output":"ok"}\n', encoding='utf-8')
        # config file for worker
        cls.config_path = cls.temp_dir / 'config.json'
        cfg = {
            "model_path": str(cls.model_dir),
            "model_input_dir": str(cls.temp_dir / 'shared'),
            "train_file": str(cls.sample_jsonl),
            "output_dir": str(cls.temp_dir / 'shared' / 'loras' / 'run1'),
            "lora_r": 8,
            "lora_alpha": 16,
            "learning_rate": 1e-4,
            "epochs": 1,
            "batch_size": 1,
            "gradient_accumulation": 1,
            "max_length": 16,
            "precision": "fp16"
        }
        cls.config_path.write_text(json.dumps(cfg), encoding='utf-8')
        # set env
        os.environ['LORA_STUDIO_WORKSPACE'] = str(cls.temp_dir)
        # import the worker after patching
        import importlib.util, sys
        spec = importlib.util.spec_from_file_location('train_worker', str(pathlib.Path('D:/AI models/tools/lora-studio/train_worker.py')))
        cls.worker = importlib.util.module_from_spec(spec)
        sys.modules['train_worker'] = cls.worker
        spec.loader.exec_module(cls.worker)
    @classmethod
    def tearDownClass(cls):
        cls.module_patcher.stop()
        shutil.rmtree(cls.temp_dir)
    def test_worker_runs(self):
        # run main with config path
        sys.argv = ['train_worker.py', '--config', str(self.config_path)]
        # capture stdout
        with mock.patch('builtins.print') as mock_print:
            self.worker.main()
        # check that output dir was created
        output_path = self.temp_dir / 'shared' / 'loras' / 'run1'
        self.assertTrue(output_path.exists())
        # Assert trainer was invoked
        self.assertTrue(created_trainer.called, "Trainer.train() was not called")
        # Assert model saved to correct output dir
        self.assertIsNotNone(captured_model_instance)
        self.assertEqual(pathlib.Path(captured_model_instance.saved_path), output_path.resolve())
        # Assert tokenizer saved to correct output dir
        # The tokenizer instance used is the one returned by AutoTokenizer.from_pretrained; capture it via a global variable
        self.assertIsNotNone(captured_tokenizer_instance)
        self.assertEqual(pathlib.Path(captured_tokenizer_instance.saved_path), output_path.resolve())
        # Verify torch_dtype passed based on precision fp16
        self.assertIn('torch_dtype', captured_model_kwargs)
        self.assertEqual(captured_model_kwargs['torch_dtype'], torch.float16)
        # final print message
        mock_print.assert_any_call('Training completed and adapter saved to', mock.ANY)

    def test_missing_safetensors_fails(self):
        # Create a model directory without any .safetensors files
        bad_model_dir = self.temp_dir / 'shared' / 'llm' / 'bad_model'
        bad_model_dir.mkdir(parents=True)
        (bad_model_dir / 'config.json').write_text(json.dumps({"model_type": "causal"}), encoding='utf-8')
        (bad_model_dir / 'tokenizer_config.json').write_text(json.dumps({}), encoding='utf-8')
        # Prepare config pointing to bad model
        bad_cfg = {
            "model_path": str(bad_model_dir),
            "model_input_dir": str(self.temp_dir / 'shared'),
            "train_file": str(self.sample_jsonl),
            "output_dir": str(self.temp_dir / 'shared' / 'loras' / 'run2'),
            "lora_r": 8,
            "lora_alpha": 16,
            "learning_rate": 1e-4,
            "epochs": 1,
            "batch_size": 1,
            "gradient_accumulation": 1,
            "max_length": 16,
            "precision": "fp16"
        }
        bad_cfg_path = self.temp_dir / 'bad_config.json'
        bad_cfg_path.write_text(json.dumps(bad_cfg), encoding='utf-8')
        # Run worker, expecting SystemExit due to missing safetensors
        sys.argv = ['train_worker.py', '--config', str(bad_cfg_path)]
        with self.assertRaises(SystemExit):
            self.worker.main()

if __name__ == '__main__':
    unittest.main()

