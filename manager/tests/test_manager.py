import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import tempfile
import threading
import time
import unittest
from urllib.request import Request, urlopen
from urllib.error import HTTPError
from unittest.mock import patch

import adapters
from app import App, Handler
from core import Store, hash_model, scan
from model_suites import inventory_summary
from gpu_memory import GIB, memory_budget
from fixtures import uma_sample, write_qwen_suite

class TempCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
    def tearDown(self): self.tmp.cleanup()
    def file(self, name, body=b'weight'):
        p=self.root/name; p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(body);return p

class InventoryTests(TempCase):
    def test_projectors_are_not_models_and_old_entries_retire(self):
        self.file('shared/llm/demo/model-Q4_K_M.gguf')
        models, _ = scan(self.root)
        store = Store(self.root/'data/index.sqlite3')
        old = dict(models[0], id='old-projector',
                   path='shared/llm/demo/components/mmproj-demo-BF16.gguf')
        old['files'] = [{'path': old['path']}]
        store.save_model(old)
        self.file(old['path'])
        self.file('shared/llm/demo/MMPROJ-F16.GGUF')
        self.file('shared/vision/projector/custom.gguf')
        self.file('shared/vision/projector/model.meta.json',
                  b'{"component_role":"vision_projector"}')
        self.file('shared/vision/standalone/model.gguf')
        models, warnings = scan(self.root)
        self.assertFalse(warnings)
        self.assertEqual(len(models), 2)
        store.replace_inventory(models)
        self.assertEqual(len(store.models()), 2)
        self.assertTrue(all(not m['missing'] for m in store.models()))
        self.assertTrue((self.root/old['path']).exists())

    def qwen_suite(self, turbo=False):
        write_qwen_suite(self.root, turbo=turbo)

    def test_comfy_suite_components_and_hash(self):
        self.qwen_suite()
        models, _ = scan(self.root)
        self.assertEqual(len(models), 1)
        m = models[0]
        self.assertEqual(m['name'], 'Qwen-Image-2.1')
        self.assertEqual(len(m['components']), 3)
        self.assertEqual(m['bytes'], 18)
        self.assertTrue(m['complete'])
        self.assertEqual(len(hash_model(self.root, m)), 3)
        app = App(self.root); app.store.replace_inventory(models)
        with self.assertRaisesRegex(ValueError, 'ComfyUI'):
            app.enqueue('load', {'model_id': m['id']})
        with self.assertRaisesRegex(ValueError, 'ComfyUI'):
            app.save_profile(m['id'], {})

    def test_missing_component_keeps_suite_identity(self):
        self.qwen_suite()
        original = scan(self.root)[0][0]
        (self.root/'shared/image/vae/qwen_image_2.1_vae_bf16.safetensors').unlink()
        models, _ = scan(self.root)
        self.assertEqual(len(models), 1)
        self.assertEqual(original['id'], models[0]['id'])
        self.assertFalse(models[0]['complete'])
        self.assertTrue(models[0]['components'][2]['missing'])
        self.assertEqual(models[0]['bytes'], 12)

    def test_shared_components_and_unrelated_weights(self):
        self.qwen_suite(); self.qwen_suite(turbo=True)
        self.file('shared/image/diffusion_models/another_model.safetensors')
        self.file('shared/image/text_encoders/another_encoder.safetensors')
        models, _ = scan(self.root)
        self.assertEqual(len(models), 4)
        self.assertEqual(len({m['id'] for m in models}), 4)
        summary = inventory_summary(models)
        self.assertEqual(summary['suites'], 2)
        self.assertEqual(summary['bytes'], 36)  # Shared files count once on disk.
        self.assertIn('another_model', [m['name'] for m in models])

    def test_migrate_old_directory_inventory_without_ghosts(self):
        self.qwen_suite()
        models, _ = scan(self.root)
        suite = models[0]
        store = Store(self.root/'data/test.sqlite')
        for i, f in enumerate(suite['files']):
            store.save_model({**suite, 'id': 'old-'+str(i), 'files': [f], 'name': Path(f['path']).parent.name})
        store.replace_inventory(models)
        self.assertEqual(len(store.models()), 1)
        self.assertFalse(store.models()[0]['missing'])
        (self.root/suite['files'][0]['path']).unlink()
        store.replace_inventory(scan(self.root)[0])
        self.assertTrue(next(m for m in store.models() if m['id'] == suite['id'])['missing'])

    def test_diffusers_named_components_not_consumed(self):
        self.qwen_suite()
        self.file('shared/image/model_index.json', b'{"_class_name":"QwenImagePipeline"}')
        self.file('shared/image/extra/extra.safetensors')
        models, _ = scan(self.root)
        self.assertEqual(len(models), 1)
        self.assertEqual(models[0]['format'], 'Diffusers')
        self.assertEqual(len(models[0]['files']), 4)

    def test_empty_and_excluded_directories(self):
        self.file('tools/hidden.gguf');self.file('cache/hidden.safetensors')
        self.assertEqual(scan(self.root)[0],[])
    def test_split_gguf_grouping_and_missing_shard(self):
        self.file('shared/llm/a-Q4_K_M-00001-of-00002.gguf')
        m=scan(self.root)[0][0]
        self.assertFalse(m['complete']);self.assertEqual(m['type'],'llm')
        self.file('shared/llm/a-Q4_K_M-00002-of-00002.gguf')
        models,_=scan(self.root)
        self.assertEqual(len(models),1);self.assertTrue(models[0]['complete'])
        self.assertEqual(m['id'],models[0]['id'])
        self.assertEqual(models[0]['bytes'],12)
    def test_two_quants_are_separate_assets(self):
        self.file('shared/llm/a-Q4_K_M.gguf');self.file('shared/llm/a-Q8_0.gguf')
        self.assertEqual(len(scan(self.root)[0]),2)
    def test_hf_index_detects_missing_file(self):
        self.file('shared/llm/test/model-00001.safetensors')
        self.file('shared/llm/test/model.safetensors.index.json',json.dumps({'weight_map':{'a':'model-00001.safetensors','b':'model-00002.safetensors'}}).encode())
        self.assertFalse(scan(self.root)[0][0]['complete'])
    def test_diffusers_is_one_pipeline(self):
        self.file('shared/image/p/model_index.json',b'{"_class_name":"TestPipeline"}')
        self.file('shared/image/p/transformer/a.safetensors')
        self.file('shared/image/p/vae/b.safetensors')
        models,_=scan(self.root)
        self.assertEqual(len(models),1);self.assertEqual(models[0]['format'],'Diffusers')
        self.assertEqual(len(models[0]['files']),2)
    def test_metadata_and_malformed_metadata(self):
        self.file('shared/m/model.onnx')
        meta=self.file('shared/m/model.meta.json',b'{"name":"custom","type":"audio"}')
        self.assertEqual(scan(self.root)[0][0]['name'],'custom')
        meta.write_text('[]');self.assertEqual(scan(self.root)[0][0]['type'],'unknown')
    def test_hash_invalidation_on_file_change(self):
        p=self.file('shared/llm/a.gguf')
        store=Store(self.root/'data/db.sqlite');models,_=scan(self.root);store.replace_inventory(models)
        m=store.models()[0];m['sha256']=hash_model(self.root,m);store.save_model(m)
        store.replace_inventory(scan(self.root)[0]);self.assertIn('sha256',store.models()[0])
        p.write_bytes(b'changed weight')
        with self.assertRaises(ValueError):hash_model(self.root,m)
        store.replace_inventory(scan(self.root)[0]);self.assertNotIn('sha256',store.models()[0])
        p.unlink();store.replace_inventory(scan(self.root)[0]);self.assertTrue(store.models()[0]['missing'])

class QueueTests(TempCase):
    def test_job_steps_survive_failure_and_ignore_retries_and_late_callbacks(self):
        store = Store(self.root/'db')
        jid = store.create_job('model_start', {})
        store.claim()
        store.record_step(jid, '文件校验通过')
        store.update_job(jid, 'waiting', '内存不足')
        store.update_job(jid, 'waiting', '内存仍不足')
        store.claim()
        store.record_step(jid, '文件校验通过')
        store.begin_load(jid)
        store.record_step(jid, '等待模型列表')
        store.update_job(jid, 'failed', 'UID 未出现在模型列表')
        store.record_step(jid, '迟到的回调')
        job = Store(self.root/'db').jobs()[0]
        self.assertEqual([s['label'] for s in job['steps']], ['文件校验通过','等待资源：内存不足','等待模型列表'])
        self.assertEqual(job['message'], 'UID 未出现在模型列表')

    def test_cancel_claimed_admission_cannot_be_revived(self):
        s=Store(self.root/'db');jid=s.create_job('model_start',{})
        self.assertEqual(s.claim()['id'],jid)
        self.assertEqual(s.jobs()[0]['state'],'waiting')
        s.cancel(jid)
        self.assertFalse(s.begin_load(jid))
        for state in ('waiting','running','succeeded','failed'):
            s.update_job(jid,state,'late worker write')
            self.assertEqual(s.jobs()[0]['state'],'cancelled')

    def test_dispatch_wins_before_cancel(self):
        s=Store(self.root/'db');jid=s.create_job('load',{})
        s.claim();self.assertTrue(s.begin_load(jid))
        with self.assertRaises(ValueError):s.cancel(jid)
        self.assertEqual(s.cancel_pending(),1)
        self.assertEqual(s.jobs()[0]['state'],'running')

    def test_exit_cancels_only_pending_tasks(self):
        s=Store(self.root/'db')
        running=s.create_job('load',{});s.claim();s.begin_load(running)
        waiting=s.create_job('model_start',{});s.claim()
        queued=s.create_job('scan',{})
        self.assertEqual(s.cancel_pending(),1)
        states={j['id']:j['state'] for j in s.jobs()}
        self.assertEqual(states,{running:'running',waiting:'cancelled',queued:'cancelled'})
        self.assertFalse(s.begin_load(waiting))

    def test_cancel_and_dispatch_race_has_one_winner(self):
        s=Store(self.root/'db')
        for _ in range(20):
            jid=s.create_job('load',{});s.claim()
            barrier=threading.Barrier(2);out=[]
            def cancel():
                barrier.wait()
                try:s.cancel(jid);out.append('cancel')
                except ValueError:pass
            thread=threading.Thread(target=cancel);thread.start();barrier.wait()
            if s.begin_load(jid):out.append('dispatch')
            thread.join()
            self.assertEqual(len(out),1)
            if out==['dispatch']:s.update_job(jid,'succeeded')

    def test_unload_bypasses_waiting_load_and_cancel(self):
        s=Store(self.root/'db');load=s.create_job('load',{})
        s.update_job(load,'waiting');unload=s.create_job('unload',{})
        self.assertEqual(s.claim()['id'],unload)
        s.cancel(load)
        self.assertEqual(next(j for j in s.jobs() if j['id']==load)['state'],'cancelled')
        with self.assertRaises(ValueError):s.cancel(unload)
    def test_restart_marks_active_tasks_interrupted(self):
        s=Store(self.root/'db');s.create_job('load',{})
        s2=Store(self.root/'db');self.assertEqual(s2.jobs()[0]['state'],'interrupted')
    def test_metrics_retention_and_order(self):
        s=Store(self.root/'db');s.add_sample({'ts':time.time()-8*86400});s.add_sample({'ts':time.time()})
        self.assertEqual(len(s.history()),1)

class FakeEngine(BaseHTTPRequestHandler):
    def log_message(self,*args):pass
    def response(self,data,status=200):
        body=json.dumps(data).encode();self.send_response(status);self.send_header('Content-Length',str(len(body)));self.end_headers();self.wfile.write(body)
    def do_GET(self):
        if self.path=='/v1/models':self.response({'data':[{'id':k} for k in self.server.models]})
        elif self.path=='/system_stats':self.response({'system':{'os':'test'},'devices':[]})
        elif self.path=='/queue':self.response({'queue_running':[],'queue_pending':[1]})
        else:self.response({'error':'missing'},404)
    def do_POST(self):
        payload=json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        self.server.last_payload=payload
        self.server.models[payload['model_uid']]=payload
        self.response({'model_uid':payload['model_uid']})
    def do_DELETE(self):
        self.server.models.pop(self.path.rsplit('/',1)[1],None);self.response({})

class EngineTests(TempCase):
    def test_cancel_during_admission_prevents_backend_dispatch(self):
        jid=self.app.enqueue('load',{'model_id':self.mid})
        job=self.app.store.claim()
        def cancel_during_budget(*args,**kwargs):
            self.app.store.cancel(jid)
            return None
        with patch('app.check_load_budget',side_effect=cancel_during_budget),patch('adapters.launch') as launch:
            self.assertIsNone(self.app.execute(job))
            launch.assert_not_called()
        self.assertEqual(self.app.store.jobs()[0]['state'],'cancelled')

    def test_detailed_profile_round_trip_and_actual_http_payload(self):
        self.profile['parameters'].update({'context_length':4096,'request_limits':2,
            'n_gpu':1,'gpu_idx':[0],'device':'cuda','replica':1})
        self.app.save_profile(self.mid,self.profile)
        reopened=App(self.root)
        self.assertEqual(reopened.config['profiles'][self.mid],self.app.config['profiles'][self.mid])
        self.assertEqual(reopened.config['profiles'][self.mid]['parameters'],self.app.prepare_profile(self.mid,self.profile)['parameters'])
        prepared=self.app.prepare_profile(self.mid,self.profile)
        expected=adapters.launch_payload(prepared,self.root/'shared/llm')
        jid=self.app.enqueue('model_start',{'model_id':self.mid})
        self.app.execute(self.app.store.claim())
        self.assertEqual(self.server.last_payload,expected)

    def test_profile_cannot_change_while_start_is_queued(self):
        self.app.enqueue('model_start',{'model_id':self.mid})
        with self.assertRaisesRegex(ValueError,'排队'):
            self.app.save_profile(self.mid,self.profile)

    def test_running_uid_cannot_change_but_next_launch_parameters_can(self):
        self.app.backends['xinference']={'online':True,'models':[{'id':'local-test'}]}
        self.profile['parameters']['context_length']=2048
        self.app.save_profile(self.mid,self.profile)
        self.profile['uid']='renamed'
        with self.assertRaisesRegex(ValueError,'UID'):
            self.app.save_profile(self.mid,self.profile)

    def test_cpu_launch_does_not_wait_for_gpu_memory(self):
        self.profile['parameters']['n_gpu']=None
        self.app.save_profile(self.mid,self.profile)
        self.profile=self.app.config['profiles'][self.mid]
        self.app.telemetry.sample={'ts':time.time(),'gpus':[], 'system_memory':{'commit_available_bytes':140*1024**3}}
        self.app.enqueue('model_start',{'model_id':self.mid})
        self.assertTrue(self.app.execute(self.app.store.claim())['verified_in_model_list'])
        self.assertIsNone(self.server.last_payload['n_gpu'])

    def test_launch_parameter_errors_do_not_overwrite_profile(self):
        import copy
        for fields in [{'replica':True},{'gpu_idx':[0,0]},{'n_gpu':0},{'request_limits':-1},
                       {'context_length':1024,'n_ctx':4096,'n_parallel':2},
                       {'custom':{'value':float('nan')}},{'replica':None}]:
            data=copy.deepcopy(self.profile);data['parameters'].update(fields)
            with self.subTest(fields=fields),self.assertRaises(ValueError):
                self.app.save_profile(self.mid,data)
            self.assertEqual(self.app.config['profiles'][self.mid],self.profile)

    def test_unsupported_local_options_cannot_bypass_form(self):
        import copy
        cases = [{'model_engine': name} for name in ['SGLang', 'llama.cpp', 'MLX']]
        cases += [{'device':'mps'}, {'n_gpu':2}, {'gpu_idx':[1]}, {'gpu_idx':[False]},
                  {'n_worker':2}, {'worker_ip':'remote'}, {'model_format':'ggufv2'},
                  {'quantization':'Int4'}, {'torch_dtype':'bfloat16'}, {'max_num_seqs':4},
                  {'enable_flash_attn':True}, {'enable_virtual_env':True},
                  {'quantization_config':{'load_in_4bit':True}}, {'envs':{'EXAMPLE':'1'}},
                  {'device':'cuda','n_gpu':None}, {'device':'cpu','n_gpu':1},
                  {'model_name':'qwen3.8','context_length':262145}]
        for fields in cases:
            data=copy.deepcopy(self.profile);data['parameters'].update(fields)
            with self.subTest(fields=fields):
                with self.assertRaises(ValueError): self.app.prepare_profile(self.mid,data)
                with self.assertRaises(ValueError): adapters.launch_payload(data,self.root/'local')
                self.assertEqual(self.app.config['profiles'][self.mid],self.profile)

    def test_old_unsupported_profile_is_rejected_at_launch(self):
        self.app.config['profiles'][self.mid]['parameters']['max_num_seqs']=4
        self.app.enqueue('load',{'model_id':self.mid})
        with self.assertRaises(ValueError): self.app.execute(self.app.store.claim())
        self.assertFalse(self.server.models)

    def test_qwen_thinking_flags_and_fixed_local_options(self):
        self.profile['parameters'].update({'model_name':'qwen3.8','enable_thinking':False,
            'reasoning_content':True,'context_length':8192})
        self.app.save_profile(self.mid,self.profile)
        self.app.enqueue('load',{'model_id':self.mid})
        self.app.execute(self.app.store.claim())
        self.assertIs(self.server.last_payload['enable_thinking'],False)
        self.assertIs(self.server.last_payload['reasoning_content'],True)
        self.assertIs(self.server.last_payload['enable_flash_attn'],False)
        self.assertIs(self.server.last_payload['enable_virtual_env'],False)

    def test_one_click_start_stop_uses_configured_uid(self):
        for kind, expected in [('model_start', True), ('model_stop', False)]:
            jid = self.app.enqueue(kind, {'model_id': self.mid})
            result = self.app.execute(self.app.store.claim())
            self.app.store.update_job(jid, 'succeeded', result=result)
            self.assertEqual(bool(self.server.models), expected)
            runtime = self.app.snapshot()['models'][0]['runtime']
            self.assertEqual(runtime['state'], 'running' if expected else 'stopped')
            self.assertEqual(runtime['can_stop'], expected)

    def test_opposite_actions_do_not_race(self):
        self.app.enqueue('model_start', {'model_id': self.mid})
        with self.assertRaisesRegex(ValueError, '已有'):
            self.app.enqueue('model_stop', {'model_id': self.mid})

    def setUp(self):
        super().setUp();self.server=ThreadingHTTPServer(('127.0.0.1',0),FakeEngine);self.server.models={}
        self.thread=threading.Thread(target=self.server.serve_forever,daemon=True);self.thread.start()
        self.endpoint=f'http://127.0.0.1:{self.server.server_port}'
        self.app=App(self.root);self.app.config['backends']['xinference']['endpoint']=self.endpoint
        self.file('shared/llm/test.safetensors');self.app.store.replace_inventory(scan(self.root)[0]);self.mid=self.app.store.models()[0]['id']
        self.profile={'uid':'local-test','estimated_gpu_gib':10,'parameters':{'model_name':'test','model_type':'LLM','model_engine':'Transformers'}}
        self.app.save_profile(self.mid,self.profile)
        self.profile=self.app.config['profiles'][self.mid]
        self.app.telemetry.sample={'ts':time.time(),'gpus':[{'total_bytes':96*1024**3,'free_bytes':80*1024**3}], 'system_memory':{'commit_available_bytes':140*1024**3}}
    def tearDown(self):
        self.server.shutdown();self.server.server_close();super().tearDown()
    def test_actual_http_adapter_launch_and_unload(self):
        jid=self.app.enqueue('load',{'model_id':self.mid});job=self.app.store.claim()
        result=self.app.execute(job);self.assertTrue(result['verified_in_model_list'])
        self.assertEqual(self.server.last_payload['model_path'],str((self.root/'shared/llm').resolve()))
        self.app.store.update_job(jid,'succeeded')
        self.app.execute({'kind':'unload','payload':{'uid':'local-test'}})
        self.assertFalse(self.server.models)
    def test_low_memory_does_not_call_launch(self):
        self.app.telemetry.sample['gpus'][0]['free_bytes']=1024**3
        jid=self.app.enqueue('load',{'model_id':self.mid});job=self.app.store.claim()
        with patch.object(self.app.stop,'wait',return_value=False):self.assertIsNone(self.app.execute(job))
        self.assertEqual(self.app.store.jobs()[0]['state'],'waiting');self.assertFalse(self.server.models)
    def test_shared_memory_allows_large_xinference_load(self):
        self.app.telemetry.sample=uma_sample()
        # Model index metadata drives the real estimator; keep the fixture file tiny.
        model = self.app.store.model(self.mid)
        model['bytes'] = 60 * GIB
        self.app.store.save_model(model)
        self.app.save_profile(self.mid, self.profile)
        estimated = self.app.config['profiles'][self.mid]['estimated_gpu_gib']
        sample = self.app.telemetry.sample
        self.assertGreater(estimated * GIB, sample['gpus'][0]['total_bytes'])
        self.assertLessEqual(
            (estimated + self.app.config['reserve_gpu_gib']) * GIB,
            memory_budget(sample)['available_bytes'],
        )
        self.app.enqueue('model_start', {'model_id': self.mid})
        job = self.app.store.claim()
        # Without shared borrowing this exact model must be rejected before HTTP launch.
        sample['gpus'][0]['is_uma'] = False
        with self.assertRaisesRegex(ValueError, '总配额'):
            self.app.execute(job)
        self.assertFalse(self.server.models)
        sample['gpus'][0]['is_uma'] = True
        result = self.app.execute(job)
        self.assertTrue(result['verified_in_model_list'])
        self.assertIn('local-test', self.server.models)
    def test_system_reserve_blocks_xinference_load(self):
        self.app.telemetry.sample=uma_sample()
        self.app.telemetry.sample['system_memory']['available_bytes']=10*1024**3
        self.app.enqueue('model_start',{'model_id':self.mid})
        with patch.object(self.app.stop,'wait'):
            self.assertIsNone(self.app.execute(self.app.store.claim()))
        self.assertFalse(self.server.models)
    def test_commit_reading_blocks_launch_when_low(self):
        self.app.telemetry.sample['gpus'][0]['name']='NVIDIA RTX Spark N1X'
        self.app.telemetry.sample['system_memory']={'commit_limit_bytes':16*1024**3,'commit_available_bytes':1*1024**3}
        self.app.enqueue('load',{'model_id':self.mid})
        with patch.object(self.app.stop,'wait'):
            self.assertIsNone(self.app.execute(self.app.store.claim()))
        self.assertFalse(self.server.models)
    def test_stale_metrics_block_load(self):
        self.app.telemetry.sample['ts']=0
        self.app.enqueue('load',{'model_id':self.mid})
        with self.assertRaisesRegex(ValueError,'读数'):self.app.execute(self.app.store.claim())
    def test_external_model_change_blocks_load(self):
        self.file('shared/llm/test.safetensors',b'new data')
        self.app.enqueue('load',{'model_id':self.mid})
        with self.assertRaisesRegex(ValueError,'变化'):self.app.execute(self.app.store.claim())
    def test_duplicate_requests_are_deduplicated(self):
        a=self.app.enqueue('load',{'model_id':self.mid});b=self.app.enqueue('load',{'model_id':self.mid})
        self.assertEqual(a,b)
    def test_no_remote_paths_or_nan_budgets(self):
        for key in ('model_path','model_uri','trust_remote_code'):
            profile=json.loads(json.dumps(self.profile));profile['parameters'][key]='remote'
            with self.assertRaises(ValueError):self.app.save_profile(self.mid,profile)
        self.profile['estimated_gpu_gib']=float('nan')
        self.app.save_profile(self.mid,self.profile)
        self.assertTrue(self.app.config['profiles'][self.mid]['estimated_gpu_gib'] > 0)
    def test_comfy_status(self):
        status=adapters.probe('comfyui',self.endpoint)
        self.assertEqual(status['pending'],1)
    def test_endpoint_boundaries(self):
        for url in ['https://example.com','http://example.com:80','http://127.0.0.1:80/path','http://user@127.0.0.1:80','http://127.0.0.1:99999']:
            with self.assertRaises(ValueError):adapters.validate_endpoint(url)

class HttpTests(TempCase):
    def test_editor_script_is_served_and_preview_is_read_only(self):
        with urlopen(self.url+'/launch-editor.js') as r:
            self.assertIn(b'function openLLMProfile',r.read())
        self.file('shared/llm/preview.safetensors')
        app=self.server.app;app.store.replace_inventory(scan(self.root)[0]);mid=app.store.models()[0]['id']
        payload={'model_id':mid,'uid':'preview-test','estimated_gpu_gib':4,
                 'parameters':{'model_type':'LLM','model_name':'test','model_engine':'Transformers',
                               'n_gpu':None,'device':'cpu'}}
        req=Request(self.url+'/api/profile/preview',data=json.dumps(payload).encode(),
                    headers={'Content-Type':'application/json','X-Desk-Token':app.token})
        with urlopen(req) as r:result=json.load(r)
        self.assertEqual(result['model_uid'],'preview-test');self.assertIsNone(result['n_gpu'])
        self.assertEqual(result['model_path'],str((self.root/'shared/llm').resolve()))
        self.assertEqual(app.config['profiles'],{});self.assertEqual(app.store.jobs(),[])

    def setUp(self):
        super().setUp();self.server=ThreadingHTTPServer(('127.0.0.1',0),Handler);self.server.app=App(self.root)
        threading.Thread(target=self.server.serve_forever,daemon=True).start();self.url=f'http://127.0.0.1:{self.server.server_port}'
    def tearDown(self):self.server.shutdown();self.server.server_close();super().tearDown()
    def test_health_and_empty_state(self):
        with urlopen(self.url+'/api/state') as r:data=json.load(r)
        self.assertEqual(data['models'],[]);self.assertIn('token',data)
    def test_exit_endpoint_cancels_pending_preserves_running(self):
        app=self.server.app
        running=app.store.create_job('load',{});app.store.claim();app.store.begin_load(running)
        pending=app.store.create_job('model_start',{});app.store.claim()
        req=Request(self.url+'/api/jobs/cancel-pending',data=b'{}',
                    headers={'Content-Type':'application/json','X-Desk-Token':app.token})
        with urlopen(req) as r:self.assertEqual(json.load(r)['running'],1)
        states={j['id']:j['state'] for j in app.store.jobs()}
        self.assertEqual(states,{running:'running',pending:'cancelled'})
        self.assertFalse(app.stop.is_set())
    def test_write_requires_token(self):
        req=Request(self.url+'/api/jobs',data=b'{"kind":"scan"}',headers={'Content-Type':'application/json'})
        with self.assertRaises(HTTPError) as ctx:urlopen(req)
        self.assertEqual(ctx.exception.code,403)
    def test_reject_cross_origin_and_host_rebinding(self):
        for headers in [{'Origin':'http://example.com'},{'Host':'attacker.example'}]:
            with self.assertRaises(HTTPError) as ctx:urlopen(Request(self.url+'/api/state',headers=headers))
            self.assertEqual(ctx.exception.code,403)
    def test_authenticated_scan_job(self):
        req=Request(self.url+'/api/jobs',data=b'{"kind":"scan","payload":{}}',headers={'Content-Type':'application/json','X-Desk-Token':self.server.app.token})
        with urlopen(req) as r:self.assertEqual(r.status,202)
        self.assertEqual(self.server.app.store.jobs()[0]['kind'],'scan')

if __name__=='__main__':unittest.main()
