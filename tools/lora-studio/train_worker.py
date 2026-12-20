import argparse
import json
import os
import sys
from pathlib import Path
# Ensure local package imports resolve to this directory
_local_dir = Path(__file__).resolve().parent
sys.path.insert(0, str(_local_dir))
# Load our helpers, then remove the data folder's parent from package discovery.
# Otherwise datasets/ is mistaken for the optional Hugging Face datasets package.
import training
import acceleration
from supervised_data import prepare_dataset as _prepare_supervised_dataset
sys.path[:] = [p for p in sys.path if Path(p or os.getcwd()).resolve() != _local_dir]


def _load_config(config_path: Path):
    if not config_path.is_file():
        raise FileNotFoundError(f'Config file not found: {config_path}')
    return json.loads(config_path.read_text(encoding='utf-8'))


def _prepare_dataset(train_file: str, tokenizer, max_length: int):
    return _prepare_supervised_dataset(train_file, tokenizer, max_length)


def _load_training_model(path, model_info, torch_dtype):
    """Load text weights only; never start training or download remote files."""
    if model_info.get('loader') == 'qwen3_5_text':
        from transformers import Qwen3_5ForCausalLM
        model, loading = Qwen3_5ForCausalLM.from_pretrained(
            str(path), local_files_only=True, trust_remote_code=False,
            dtype=torch_dtype, output_loading_info=True,
        )
        # Transformers removes the language_model prefix and ignores vision/MTP
        # weights. Missing text weights must fail rather than train random weights.
        problems = {key: loading.get(key) for key in
                    ('missing_keys', 'mismatched_keys', 'unexpected_keys', 'error_msgs') if loading.get(key)}
        if problems:
            raise ValueError(f'Qwen3.5 text checkpoint did not load completely: {problems}')
    else:
        from transformers import AutoModelForCausalLM
        model = AutoModelForCausalLM.from_pretrained(
            str(path), local_files_only=True, trust_remote_code=False, torch_dtype=torch_dtype)
    model.config.use_cache = False
    return model


def main():
    parser = argparse.ArgumentParser(description='LoRA SFT training worker')
    parser.add_argument('--config', required=True, help='Path to JSON config file')

    args = parser.parse_args()

    cfg = _load_config(Path(args.config))
    from acceleration import prepare_runtime
    prepare_runtime(cfg)
    # Lazy imports
    try:
        import torch
        from transformers import AutoTokenizer, AutoModelForCausalLM, TrainingArguments, Trainer
        from peft import LoraConfig, get_peft_model
        # Validation utilities
        from training import validate_config, validate_dataset, inspect_selected_model, validate_output_path
    except ImportError as e:
        sys.stderr.write(f'Import error: {e}\n')
        sys.exit(1)
    # Resolve workspace and output dir (absolute)
    try:
        output_dir = validate_output_path(cfg.get('output_dir'))
    except ValueError as e:
        sys.stderr.write(f'{e}\n')
        sys.exit(1)
    # Validate configuration, dataset and model before creating any directories
    try:
        validate_config(cfg)
    except Exception as e:
        sys.stderr.write(f'Config validation error: {e}\n')
        sys.exit(1)
    # Validate dataset
    dataset_info = validate_dataset(Path(cfg['train_file']).expanduser().resolve())
    if not dataset_info.get('valid', False):
        sys.stderr.write('Dataset validation failed\n')
        sys.exit(1)
    # Resolve and inspect model path
    model_path = cfg['model_path']
    p = Path(model_path).expanduser().resolve()
    try:
        model_info = inspect_selected_model(cfg)
        p = Path(model_info['model_path'])
    except Exception as e:
        sys.stderr.write(f'Model inspection error: {e}\n')
        sys.exit(1)
    # Apply the explicit profile before creating model layers. Failure must stop loading.
    from acceleration import configure_worker
    operators = configure_worker(cfg, model_info)
    print('Training operators: ' + json.dumps(operators), flush=True)
    # Validate and load tokenizer and model (local only)
    tokenizer = AutoTokenizer.from_pretrained(str(p), local_files_only=True, trust_remote_code=False)
    # Map precision to torch dtype and pass to model loading
    precision = cfg.get('precision', 'fp32')
    dtype_map = {'fp16': torch.float16, 'bf16': torch.bfloat16, 'fp32': torch.float32}
    torch_dtype = dtype_map.get(precision, torch.float32)
    model = _load_training_model(p, model_info, torch_dtype)
    # PEFT LoRA config
    lora_cfg = LoraConfig(
        r=int(cfg.get('lora_r', 8)),
        lora_alpha=int(cfg.get('lora_alpha', 16)),
        target_modules=cfg.get('target_modules', model_info.get('default_target_modules')),
        lora_dropout=float(cfg.get('lora_dropout', 0.0)),
        bias='none',
        task_type='CAUSAL_LM',
    )
    model = get_peft_model(model, lora_cfg)
    # Prepare dataset
    train_file = cfg['train_file']
    max_len = int(cfg.get('max_length', 512))
    train_dataset = _prepare_dataset(train_file, tokenizer, max_len)
    # Failed loading must leave no output directory; recheck before creating it.
    validate_output_path(str(output_dir))
    output_dir.mkdir(parents=True)
    # Training arguments mapping
    # Prepare TrainingArguments with proper handling of epochs (float) and save steps
    num_epochs = float(cfg.get('epochs', 1))
    save_steps_cfg = cfg.get('save_steps')
    if save_steps_cfg:
        save_steps = int(save_steps_cfg)
        save_strategy = 'steps'
    else:
        save_steps = None
        save_strategy = 'no'
    training_args = TrainingArguments(
        output_dir=str(output_dir),
        num_train_epochs=num_epochs,
        per_device_train_batch_size=int(cfg.get('batch_size', 1)),
        gradient_accumulation_steps=int(cfg.get('gradient_accumulation', 1)),
        learning_rate=float(cfg.get('learning_rate', 1e-4)),
        fp16=(cfg.get('precision') == 'fp16'),
        bf16=(cfg.get('precision') == 'bf16'),
        logging_steps=10,
        save_steps=save_steps,
        save_strategy=save_strategy,
        report_to=[],
        push_to_hub=False,
        remove_unused_columns=False,
    )
    trainer = Trainer(
        model=model,
        args=training_args,
        train_dataset=train_dataset,
    )
    # Run training (in real use case)
    trainer.train()
    # Save adapter and tokenizer
    model.save_pretrained(str(output_dir))
    tokenizer.save_pretrained(str(output_dir))
    print('Training completed and adapter saved to', output_dir)

if __name__ == '__main__':
    main()

