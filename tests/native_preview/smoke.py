from pathlib import Path
import json,urllib.request as u,time,sys,subprocess,zipfile,socket
import uuid
d=Path('data/native-preview',uuid.uuid4().hex[:8]).resolve()
if not d.exists():
 zipfile.ZipFile(d.parent/'Model-Desk-Standard-preview-arm64.zip').extractall(d)
 subprocess.run([sys.executable,str(Path(__file__).with_name('tiny.py')),str(d)],check=True)
for port in (19872,18083):
 with socket.socket() as sock:sock.bind(('127.0.0.1',port))
exe=str(d/'Model Desk.exe')
def call(path,data=None,base='http://127.0.0.1:19872',headers={}):
 req=u.Request(base+path,data=json.dumps(data).encode() if data!=None else None,headers={'Content-Type':'application/json',**headers})
 try:return json.load(u.build_opener(u.ProxyHandler({})).open(req,timeout=20))
 except u.HTTPError as e:raise Exception(e.read()[:400].decode())
def job(kind,**payload):
 i=post('/api/jobs',dict(kind=kind,payload=payload))['id']
 for k in range(45):
  time.sleep(1)
  j=next(x for x in call('/api/state')['jobs'] if x['id']==i)
  if j['state']=='succeeded':print(kind,'ok');return
  if j['state']=='failed' or k>15 and j['state']=='waiting':raise Exception(j['message'])
 raise Exception('timeout')
p=subprocess.Popen([exe,'--diagnostic','--port','19872'],cwd=d,creationflags=0x08000000)
try:
 s=None
 for _ in range(38):
  time.sleep(1)
  try:s=call('/api/state');break
  except OSError:pass
 assert s and Path(s['root'])==d and s['native_gguf']
 print('xinference enabled',s['settings']['backends']['xinference']['enabled'])
 def post(path,data):return call(path,data,headers={'X-Desk-Token':s['token']})
 post('/api/settings',dict(s['settings'],reserve_gpu_gib=2))
 job('scan')
 m=call('/api/state')['models'][0]
 print(m['name'],m['runtime'])
 mid=m['id']
 post('/api/profile',dict(model_id=mid,uid='tiny-test',parameters=dict(model_type='LLM',model_engine='llama.cpp',model_name='llama',model_format='ggufv2',quantization='Q4_K_M',context_length=2048,n_gpu_layers=0,n_threads=2,ngram_enabled=False)))
 job('model_start',model_id=mid)
 k=post('/api/profile/api-key',dict(model_id=mid))
 print(call('/api/state')['models'][0]['runtime'])
 h={'Authorization':'Bearer '+k['api_key']}
 r=call('/v1/chat/completions',dict(model='tiny-test',messages=[dict(role='user',content='hello')],max_tokens=5),k['endpoint'],h)
 print(r['usage'])
 try:call('/v1/chat/completions',{},k['endpoint'])
 except Exception as err:
  print('no-key',str(err)[:100])
  assert 'key' in str(err).lower() or 'unauthorized' in str(err).lower()
 else:raise Exception('no auth')
 req=u.Request(k['endpoint']+'/v1/chat/completions',data=json.dumps(dict(model='tiny-test',messages=[dict(role='user',content='test')],max_tokens=4,stream=True)).encode(),headers={'Content-Type':'application/json',**h})
 with u.build_opener(u.ProxyHandler({})).open(req,timeout=15) as res:
  out=res.read()
  assert b'[DONE]' in out and b'choices' in out
  print('stream ok',len(out))

 job('model_stop',model_id=mid)
 assert not call('/api/state')['models'][0]['runtime']['can_stop']
finally:
 subprocess.run([exe,'--exit','--port','19872'],cwd=d,creationflags=0x08000000,timeout=12)
 p.wait(12)

