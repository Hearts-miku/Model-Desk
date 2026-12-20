import sys, pathlib, json
sys.path.append('D:/AI models/tools/lora-studio')
import training
bad_cfg = {"model_path": "D:/AI models/shared/llm/dummy.gguf", "train_file": "dummy.jsonl", "lora_r": -5, "precision": "bogus", "learning_rate": "NaN"}
try:
    training.validate_config(bad_cfg)
except Exception as e:
    print('Error:', e)
