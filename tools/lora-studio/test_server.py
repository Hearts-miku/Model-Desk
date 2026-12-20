import subprocess, time, sys, json, os
import urllib.request
import urllib.error

BASE_URL = 'http://127.0.0.1:8766'
PYTHON = r'D:\AI models\tools\python\python.exe'

def start_server():
    # launch server in background
    proc = subprocess.Popen([PYTHON, '-u', 'server.py'], cwd=os.path.dirname(__file__), stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    # wait a moment for server to start
    time.sleep(2)
    return proc

def http_get(path):
    req = urllib.request.Request(BASE_URL + path)
    with urllib.request.urlopen(req) as resp:
        return json.loads(resp.read().decode())

def http_post(path, data, token):
    req = urllib.request.Request(BASE_URL + path, data=json.dumps(data).encode('utf-8'), method='POST')
    req.add_header('Content-Type', 'application/json')
    req.add_header('Authorization', f'Bearer {token}')
    with urllib.request.urlopen(req) as resp:
        return json.loads(resp.read().decode())

def main():
    proc = start_server()
    try:
        health = http_get('/health')
        token = http_get('/token')['token']
        # Save minimal config
        config = {
            "model_path": "D:/AI models/shared/llm/dummy.gguf",
            "train_file": "D:/AI models/data/lora-tool-development/sample.jsonl",
            "lora_r": 8,
            "lora_alpha": 16,
            "lora_dropout": 0.1,
            "target_modules": "q_proj,k_proj",
            "learning_rate": "2e-4",
            "epochs": 3,
            "batch_size": 4,
            "gradient_accumulation": 2,
            "max_length": 512,
            "precision": "fp16",
            "output_dir": "D:/AI models/shared/image/loras/output"
        }
        save_resp = http_post('/config', config, token)
        # Validate dataset
        validate_resp = http_post('/validate', {"train_file": config['train_file']}, token)
        # Preview command
        preview_resp = http_post('/preview', config, token)
        report = {
            "health": health,
            "token": token,
            "save_resp": save_resp,
            "validate": validate_resp,
            "preview": preview_resp,
        }
        # write report
        # Write report to workspace data directory
        report_path = os.path.join('D:/AI models', 'data', 'lora-tool-development', 'REPORT.md')
        os.makedirs(os.path.dirname(report_path), exist_ok=True)
        with open(report_path, 'w', encoding='utf-8') as f:
            f.write('# LoRA Studio 实际运行报告\n\n')
            f.write('## 请求结果\n')
            f.write('```json\n')
            json.dump(report, f, ensure_ascii=False, indent=2)
            f.write('\n```\n')
        # Do not expose token in report
        # Redact token
        report['token'] = '<redacted>'
        with open(report_path, 'w', encoding='utf-8') as f:
            f.write('# LoRA Studio 实际运行报告\n\n')
            f.write('## 请求结果 (token redacted)\n')
            f.write('```json\n')
            json.dump(report, f, ensure_ascii=False, indent=2)
            f.write('\n```\n')
        print('Report written to', report_path)
    finally:
        proc.terminate()
        proc.wait()

if __name__ == '__main__':
    main()
