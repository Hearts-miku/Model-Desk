"""Read-only backend smoke checks. GPU tensors are synthetic; no models are used."""
from pathlib import Path
import json
import subprocess
import sys

import adapters
from core import scan, read_json
from services import environment

ROOT = Path(__file__).resolve().parents[1]
PROBE = r'''
import json,platform,importlib.metadata as md
import torch, torchvision, torchaudio
assert torch.cuda.is_available(), 'CUDA unavailable'
a=torch.arange(4096,device='cuda',dtype=torch.float32).reshape(64,64)/4096
b=a@a.T
torch.cuda.synchronize()
assert torch.isfinite(b).all().item()
boxes=torch.tensor([[0,0,10,10],[1,1,9,9]],device='cuda',dtype=torch.float32)
scores=torch.tensor([0.9,0.8],device='cuda')
kept=torchvision.ops.nms(boxes,scores,0.5).cpu().tolist()
assert kept==[0]
print(json.dumps({'architecture':platform.machine(),'python':platform.python_version(),
 'torch':torch.__version__,'torchvision':torchvision.__version__,'torchaudio':torchaudio.__version__,
 'cuda':torch.version.cuda,'gpu':torch.cuda.get_device_name(0),
 'gpu_total_gib':torch.cuda.get_device_properties(0).total_memory/1024**3,
 'matrix_test':True,'cuda_nms_test':True,'sum':b.sum().item()}))
'''


if __name__ == '__main__':
    report = {}
    for kind in ('comfyui', 'xinference'):
        python = ROOT/'tools/backends'/kind/'env/python.exe'
        result = subprocess.run([str(python), '-X', 'utf8', '-c', PROBE], env=environment(ROOT),
                                capture_output=True, text=True, encoding='utf-8', timeout=120, check=True)
        report[kind] = json.loads(result.stdout.strip().splitlines()[-1])
        key = read_json(ROOT/'configs/private/xinference-access.json', {}).get('api_key') if kind=='xinference' else None
        report[kind]['api'] = adapters.probe(kind, 'http://127.0.0.1:'+('8188' if kind=='comfyui' else '9997'),api_key=key)
    models, warnings = scan(ROOT)
    report['inventory_count'] = len(models)
    report['scan_warnings'] = warnings
    assert not models, 'Unexpected model files in this empty installation'
    assert report['xinference']['api']['models'] == []
    assert report['comfyui']['api']['running'] == report['comfyui']['api']['pending'] == 0
    target = ROOT/'data/backend-verification.json'
    target.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(report, ensure_ascii=False, indent=2))
