import os, sys, json, urllib.request
from pathlib import Path
ROOT=Path(sys.argv[1])
cuda='/opt/vllm-env/lib/python3.12/site-packages/nvidia/cu13'
os.environ.update({'XOSCAR_AUTH_KEY':(ROOT/'configs/private/xoscar.key').read_text().strip(),'XINFERENCE_HOME':'/opt/modeldesk/xinference','XINFERENCE_ENABLE_VIRTUAL_ENV':'0','HF_HUB_OFFLINE':'1','TRANSFORMERS_OFFLINE':'1','HF_HOME':'/opt/vllm-cache/huggingface','TRITON_CACHE_DIR':'/opt/vllm-cache/triton','CUDA_HOME':cuda,'LIBRARY_PATH':cuda+'/lib:/usr/lib/wsl/lib','LD_LIBRARY_PATH':cuda+'/lib:/usr/lib/wsl/lib','VLLM_USE_DEEP_GEMM':'0','VLLM_NO_USAGE_STATS':'1','DO_NOT_TRACK':'1','NO_PROXY':'127.0.0.1,localhost','PATH':'/opt/xinference-worker-env/bin:/opt/vllm-env/bin:'+cuda+'/bin:'+os.environ['PATH']})
if __name__=='__main__':
    import logging
    logging.basicConfig(level=logging.INFO)
    from xinference.deploy.worker import main
    opener=urllib.request.build_opener(urllib.request.ProxyHandler({}))
    import time
    for attempt in range(120):
        try:
            address=json.load(opener.open('http://127.0.0.1:9997/v1/address',timeout=5))
            break
        except Exception:
            if attempt==119: raise
            time.sleep(2)
    main(address='127.0.0.1:19978',supervisor_address=address,supervisor_endpoint='http://127.0.0.1:9997',metrics_exporter_host='127.0.0.1',metrics_exporter_port=19979)
