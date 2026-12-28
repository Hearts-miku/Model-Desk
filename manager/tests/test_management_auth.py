import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import tempfile, threading, time, unittest
from unittest.mock import patch
from app import App
from core import scan
import adapters

class ManagementAuthTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.calls=[]; self.loaded=False
        owner=self
        class Backend(BaseHTTPRequestHandler):
            def log_message(self, *args): pass
            def handle_request(self):
                body=json.loads(self.rfile.read(int(self.headers.get('Content-Length',0))) or b'{}')
                auth=self.headers.get('Authorization')
                owner.calls.append((self.command,self.path,auth,body))
                code=200; result={}
                if self.path=='/token': result={'access_token':'admin-session'}
                elif self.command=='GET':
                    result={'data':[{'id':'test-model'}] if owner.loaded else []}
                    if auth!='Bearer query-key': code=403
                elif auth!='Bearer admin-session': code=403
                elif self.command=='POST': owner.loaded=True
                elif self.command=='DELETE': owner.loaded=False; result=None
                self.send_response(code); self.send_header('Content-Type','application/json'); self.end_headers()
                self.wfile.write(json.dumps(result).encode())
            do_GET=do_POST=do_DELETE=handle_request
        self.server=ThreadingHTTPServer(('127.0.0.1',0),Backend)
        self.thread=threading.Thread(target=self.server.serve_forever,daemon=True);self.thread.start()
        self.endpoint='http://127.0.0.1:'+str(self.server.server_port)
        p=self.root/'configs/private';p.mkdir(parents=True)
        (p/'xinference-access.json').write_text(json.dumps({'endpoint':self.endpoint,'api_key':'query-key'}))
        (p/'xinference-login.json').write_text(json.dumps({'username':'admin','password':'test-password'}))
        weights=self.root/'shared/llm/test/model.safetensors';weights.parent.mkdir(parents=True);weights.write_bytes(b'test')
        self.app=App(self.root); self.model=scan(self.root)[0][0];self.app.store.replace_inventory([self.model])
        self.app.config['backends']['xinference']['endpoint']=self.endpoint
        self.app.config['profiles'][self.model['id']]={'uid':'test-model','parameters':{'model_name':'test','model_type':'LLM','model_engine':'Transformers'},'estimated_gpu_gib':1}
        self.app.telemetry.sample={'ts':time.time(),'gpus':[{'total_bytes':100*1024**3,'free_bytes':90*1024**3}], 'system_memory':{'commit_available_bytes':140*1024**3}}
    def tearDown(self):
        self.server.shutdown();self.server.server_close();self.thread.join();self.tmp.cleanup()
    def test_reveal_service_key(self):
        from app import Handler
        from http.client import HTTPConnection
        with ThreadingHTTPServer(('127.0.0.1',0),Handler) as server:
            server.app=self.app
            threading.Thread(target=server.serve_forever,daemon=True).start()
            try:
                def request(token):
                    conn=HTTPConnection(*server.server_address,timeout=5)
                    try:
                        conn.request('POST','/api/profile/api-key','{}',
                                     {'Content-Type':'application/json','X-Desk-Token':token})
                        response=conn.getresponse()
                        self.assertEqual(response.getheader('Cache-Control'),'no-store')
                        return response.status,json.loads(response.read())
                    finally:
                        conn.close()
                self.assertEqual(request('')[0],403)
                self.assertEqual(request(self.app.token),(200,{'endpoint':self.endpoint,'api_key':'query-key'}))
                self.app.config['backends']['xinference']['endpoint']='http://localhost:1111'
                self.assertEqual(request(self.app.token)[1]['api_key'],'')
            finally:
                server.shutdown()

    def test_load_unload_use_admin_while_probes_use_query_key(self):
        self.app.store.create_job('load',{'model_id':self.model['id']})
        result=self.app.execute(self.app.store.claim())
        self.assertTrue(result['verified_in_model_list']);self.assertTrue(self.loaded)
        result=self.app.execute({'id':'stop','kind':'unload','payload':{'uid':'test-model'}})
        self.assertTrue(result['verified_absent_from_model_list'])
        self.assertIsNone(result['response'])
        self.assertFalse(self.loaded)
        self.assertEqual(sum(path=='/token' for _,path,_,_ in self.calls),2)
        self.assertNotIn('admin-session',json.dumps(self.app.snapshot()))
    def test_changed_endpoint_never_receives_credentials(self):
        with self.assertRaises(ValueError):self.app.management_key('http://127.0.0.1:1')
        self.assertEqual(self.calls,[])
    def test_login_error_is_redacted_and_does_not_fallback(self):
        with patch('adapters.request',side_effect=RuntimeError('test-password admin-session')):
            with self.assertRaises(RuntimeError) as ctx:self.app.management_key(self.endpoint)
        self.assertNotIn('test-password',str(ctx.exception));self.assertNotIn('admin-session',str(ctx.exception))
    def test_invalid_login_response_is_rejected(self):
        with patch('adapters.request',return_value={'access_token':None}):
            with self.assertRaises(RuntimeError):self.app.management_key(self.endpoint)
    def test_no_admin_config_keeps_legacy_auth(self):
        (self.root/'configs/private/xinference-login.json').unlink()
        self.assertEqual(self.app.management_key(self.endpoint),'query-key')
