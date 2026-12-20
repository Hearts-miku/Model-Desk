"""Model loading and worker routing regression; all training dependencies mocked."""
import json
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

original_import_path = sys.path[:]
sys.path.append(str(Path(__file__).resolve().parents[1]))
import training
import train_worker
sys.path[:] = original_import_path


class Qwen35Tests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        env = patch.dict(os.environ, {'LORA_STUDIO_WORKSPACE': str(self.root)})
        env.start()
        self.addCleanup(env.stop)
        self.model = self.root / 'tools/lora-studio/input-models/qwen'
        self.model.mkdir(parents=True)
        self.model_config = {'model_type': 'qwen3_5', 'architectures': ['Qwen3_5ForConditionalGeneration'],
                             'text_config': {'model_type': 'qwen3_5_text'}}
        self.write_model_config()
        (self.model / 'tokenizer.json').write_text('{}')
        (self.model / 'model.safetensors').write_bytes(b'fixture')
        self.data = self.root / 'data.jsonl'
        self.data.write_text('{"output":"ok"}\n')
        self.out = self.root / 'tools/lora-studio/output-models/run'
        self.cfg = {'model_path': str(self.model), 'train_file': str(self.data),
                    'output_dir': str(self.out), 'precision': 'bf16'}
        self.transformers = MagicMock()
        self.loaded = MagicMock()
        self.transformers.Qwen3_5ForCausalLM.from_pretrained.return_value = (self.loaded, {})
        self.transformers.AutoModelForCausalLM.from_pretrained.return_value = self.loaded
        self.peft = MagicMock()
        self.peft.get_peft_model.side_effect = lambda model, config: model
        modules = patch.dict(sys.modules, {'torch': types.SimpleNamespace(float16='fp16', bfloat16='bf16', float32='fp32'),
                                          'transformers': self.transformers, 'peft': self.peft})
        modules.start()
        self.addCleanup(modules.stop)
        operators = patch.dict(sys.modules, {
            'transformers.utils.import_utils': types.SimpleNamespace(),
            'transformers.models.qwen3_5.modeling_qwen3_5': types.SimpleNamespace()})
        operators.start()
        self.addCleanup(operators.stop)

    def write_model_config(self):
        (self.model / 'config.json').write_text(json.dumps(self.model_config))

    def run_worker(self):
        config = self.root / 'job.json'
        config.write_text(json.dumps(self.cfg))
        with patch.object(sys, 'argv', ['worker', '--config', str(config)]), \
             patch.object(train_worker, '_prepare_dataset', return_value=[{'input_ids': [1], 'labels': [1]}]):
            train_worker.main()

    def test_worker_qwen_input_and_output_roots(self):
        self.run_worker()
        call = self.transformers.Qwen3_5ForCausalLM.from_pretrained.call_args
        self.assertEqual(Path(call.args[0]), self.model)
        self.assertTrue(call.kwargs['local_files_only'])
        self.assertFalse(call.kwargs['trust_remote_code'])
        self.assertTrue(call.kwargs['output_loading_info'])
        self.assertEqual(call.kwargs['dtype'], 'bf16')
        self.transformers.AutoModelForCausalLM.from_pretrained.assert_not_called()
        self.assertEqual(self.peft.LoraConfig.call_args.kwargs['target_modules'], 'all-linear')
        self.assertFalse(self.loaded.config.use_cache)
        self.loaded.save_pretrained.assert_called_once_with(str(self.out))
        self.assertTrue(self.out.is_dir())

    def test_generic_model_under_input_root_and_legacy_output(self):
        self.model_config = {'architectures': ['LlamaForCausalLM']}
        self.write_model_config()
        self.cfg['output_dir'] = str(self.root / 'shared/loras/run')
        self.run_worker()
        self.transformers.AutoModelForCausalLM.from_pretrained.assert_called_once()
        self.transformers.Qwen3_5ForCausalLM.from_pretrained.assert_not_called()

    def test_missing_text_weights_abort_before_output_or_training(self):
        self.transformers.Qwen3_5ForCausalLM.from_pretrained.return_value = (self.loaded, {'missing_keys': ['model.layers.0.weight']})
        with self.assertRaisesRegex(ValueError, 'did not load completely'):
            self.run_worker()
        self.assertFalse(self.out.exists())
        self.transformers.Trainer.assert_not_called()

    def test_output_escape_aborts_before_loading(self):
        self.cfg['output_dir'] = str(self.root / 'tools/lora-studio/output-models/../escape')
        with self.assertRaises(SystemExit):
            self.run_worker()
        self.transformers.Qwen3_5ForCausalLM.from_pretrained.assert_not_called()
        self.transformers.Trainer.assert_not_called()

    def test_model_outside_selected_subdirectory_aborts_before_loading(self):
        chosen = self.model.parent / 'other-group'
        chosen.mkdir()
        self.cfg['model_input_dir'] = str(chosen)
        with self.assertRaises(SystemExit):
            self.run_worker()
        self.transformers.Qwen3_5ForCausalLM.from_pretrained.assert_not_called()
        self.transformers.Trainer.assert_not_called()
        self.assertFalse(self.out.exists())

    def test_input_prefix_lookalike_aborts_before_loading(self):
        self.cfg['model_path'] = str(self.root / 'tools/lora-studio/input-models-other/qwen')
        with self.assertRaises(SystemExit):
            self.run_worker()
        self.transformers.Qwen3_5ForCausalLM.from_pretrained.assert_not_called()
        self.assertFalse(self.out.exists())

    def test_invalid_text_config_and_nested_quantization_rejected(self):
        for text in ({}, {'model_type': 'qwen3_5_moe_text'}, {'model_type': 'qwen3_5_text', 'quantization_config': {'bits': 4}}):
            with self.subTest(text=text):
                self.model_config['text_config'] = text
                self.write_model_config()
                with self.assertRaises(ValueError):
                    training.inspect_model(str(self.model))

    def test_missing_shard_rejected(self):
        (self.model / 'model.safetensors.index.json').write_text(json.dumps({'weight_map': {'weight': 'missing.safetensors'}}))
        with self.assertRaisesRegex(ValueError, 'Shard file missing'):
            training.inspect_model(str(self.model))

    def test_all_linear_option_keeps_peft_special_value(self):
        self.cfg['target_modules'] = 'all-linear'
        self.assertEqual(training.validate_config(self.cfg)['target_modules'], 'all-linear')

    def test_chat_template_uses_supported_conversation_argument(self):
        tokenizer = MagicMock()
        tokenizer.pad_token_id = 0
        tokenizer.eos_token_id = 3
        tokenizer.eos_token = '<eos>'
        tokenizer.all_special_tokens = ['<eos>']
        tokenizer.apply_chat_template.side_effect = lambda conversation, tokenize, add_generation_prompt, enable_thinking: ('prefix' if add_generation_prompt else 'prefixhello<eos>\n')
        tokenizer.side_effect = lambda text, add_special_tokens: {'input_ids': {'prefix': [1], 'prefixhello<eos>': [1, 2, 3]}[text]}
        messages = [{'role': 'user', 'content': 'hi'}, {'role': 'assistant', 'content': 'hello'}]
        self.data.write_text(json.dumps({'messages': messages}) + '\n')
        rows = train_worker._prepare_dataset(str(self.data), tokenizer, 4)
        self.assertEqual(tokenizer.apply_chat_template.call_count, 2)
        calls = tokenizer.apply_chat_template.call_args_list
        self.assertEqual(calls[0].args, (messages[:1],))
        self.assertEqual(calls[1].args, (messages,))
        self.assertEqual(calls[0].kwargs, dict(tokenize=False, add_generation_prompt=True, enable_thinking=False))
        self.assertEqual(calls[1].kwargs, dict(tokenize=False, add_generation_prompt=False, enable_thinking=False))
        self.assertEqual(rows[0]['labels'], [-100, 2, 3, -100])
        self.assertEqual(rows[0]['attention_mask'], [1, 1, 1, 0])

if __name__ == '__main__':
    unittest.main()

