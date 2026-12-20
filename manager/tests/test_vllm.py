import copy
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch, Mock

from app import App
from core import scan
from launch_config import validate_parameters
from model_budget import estimate_model
from model_control import runtime_status
from vllm_backend import manifest, observe_load_log, Vllm
import adapters

class VllmTests(unittest.TestCase):
    def test_load_log_tracks_only_current_launch(self):
        log = self.root/'engine.log'
        log.write_bytes(b'Graph capturing finished\n')
        steps = []
        with observe_load_log(log, steps.append):
            with log.open('ab') as stream:
                stream.write(b'Loading safetensors checkpoint shards: 50% Completed | 1/2\rLoading weights took 2 seconds\n')
        self.assertEqual(steps, ['权重分片已读取 1/2', '权重加载完成'])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.path = self.root/'shared/llm/test'
        self.path.mkdir(parents=True)
        (self.path/'model.safetensors').write_bytes(b'fixture')
        (self.path/'config.json').write_text(json.dumps({'architectures':['Qwen3_5MoeForConditionalGeneration'],'model_type':'qwen3_5_moe'}))
        self.app = App(self.root)
        self.live_patch=patch.object(self.app,'check_backend',return_value={'models':[]})
        self.live_patch.start()
        self.models = scan(self.root)[0]
        self.app.store.replace_inventory(self.models)
        self.model = self.models[0]
        self.mid = self.model['id']
        self.profile = {'uid':'test-qwen','parameters':{'model_type':'LLM','model_name':'qwen3.6',
            'model_engine':'Transformers','context_length':131072,'request_limits':2,'device':'cuda'}}
        self.app.save_profile(self.mid,self.profile)

    def tearDown(self):
        self.live_patch.stop()
        self.temp.cleanup()

    def test_switch_roundtrip_restores_long_context(self):
        self.app.switch_engine(self.mid,'vLLM')
        active = self.app.config['profiles'][self.mid]
        self.assertEqual(active['parameters']['context_length'],4096)
        self.assertEqual(active['engine_profiles']['Transformers']['context_length'],131072)
        self.app.switch_engine(self.mid,'Transformers')
        self.assertEqual(self.app.config['profiles'][self.mid]['parameters'],self.profile['parameters'])
        self.app.switch_engine(self.mid,'vLLM')
        self.assertEqual(self.app.config['profiles'][self.mid]['parameters']['kv_cache_gib'],1)

    def test_live_engine_cannot_switch(self):
        self.app.backends['xinference']={'models':[{'id':'test-qwen'}]}
        with self.assertRaisesRegex(ValueError,'停止'):
            self.app.switch_engine(self.mid,'vLLM')
        self.assertEqual(self.app.config['profiles'][self.mid]['parameters']['model_engine'],'Transformers')

    def test_fresh_live_state_blocks_switch_after_restart(self):
        self.app.check_backend.return_value={'models':[{'id':'test-qwen'}]}
        with self.assertRaisesRegex(ValueError,'停止'):
            self.app.switch_engine(self.mid,'vLLM')

    def test_repeated_start_is_idempotent(self):
        self.app.switch_engine(self.mid,'vLLM')
        with patch.object(self.app.vllm,'status',return_value={'models':[{'id':'test-qwen'}]}),patch.object(self.app.vllm,'start') as start:
            result=self.app.execute({'id':'test','kind':'model_start','payload':{'model_id':self.mid}})
        self.assertTrue(result['already_in_state'])
        start.assert_not_called()

    def test_cache_invalidates_config_and_weight_changes(self):
        _,_,key = manifest(self.root,self.model)
        (self.path/'config.json').write_text('{}')
        self.assertNotEqual(key,manifest(self.root,self.model)[2])
        key = manifest(self.root,self.model)[2]
        (self.path/'model.safetensors').write_bytes(b'changed')
        self.assertNotEqual(key,manifest(self.root,self.model)[2])

    def test_external_source_rejected(self):
        with self.assertRaises(ValueError):
            manifest(self.root,{'path':'../outside'})

    def test_explicit_kv_budget_does_not_multiply_by_concurrency(self):
        p = {'model_type':'LLM','model_engine':'vLLM','kv_cache_gib':2,'request_limits':8}
        estimate = estimate_model(self.root,self.model,p)
        self.assertEqual(estimate['cache_gib'],2)
        self.assertEqual(estimate['context_length'],4096)

    def test_unsupported_vllm_resource_combinations(self):
        self.app.switch_engine(self.mid,'vLLM')
        p = self.app.config['profiles'][self.mid]['parameters']
        for extra in ({'replica':2},{'n_gpu':None},{'kv_cache_gib':9},{'request_limits':9}):
            with self.subTest(extra=extra), self.assertRaises(ValueError):
                validate_parameters(dict(p,**extra))

    def test_runtime_routes_to_vllm_and_preserves_uid(self):
        self.app.switch_engine(self.mid,'vLLM')
        state = runtime_status(self.model,{'vllm':{'online':True,'models':[{'id':'test-qwen'}]}},
                               self.app.config['profiles'],[])
        self.assertEqual(state['backend'],'vllm')
        self.assertTrue(state['can_stop'])
        self.assertFalse(state['can_start'])

    def test_vllm_load_uses_worker_control_plane(self):
        self.app.switch_engine(self.mid,'vLLM')
        self.app.telemetry.sample={'ts':time.time(),'gpus':[{'total_bytes':96*1024**3,'free_bytes':80*1024**3}],
                                  'system_memory':{'commit_available_bytes':140*1024**3}}
        with patch.object(self.app,'check_backend',return_value={'models':[]}), \
             patch.object(self.app.vllm,'status',return_value={'models':[]}), \
             patch.object(self.app.vllm,'start',return_value={'verified':True}) as start, \
             patch('adapters.launch') as old:
            self.app.store.create_job('load',{'model_id':self.mid})
            result=self.app.execute(self.app.store.claim())
        self.assertTrue(result['verified'])
        start.assert_called_once()
        old.assert_not_called()

    def test_stop_routes_without_loading_or_touching_other_models(self):
        self.app.switch_engine(self.mid,'vLLM')
        with patch.object(self.app.vllm,'stop',return_value={'stopped':True}) as stop, \
             patch.object(self.app.vllm,'status',return_value={}),patch('adapters.unload') as old:
            self.app.execute({'id':'test','kind':'model_stop','payload':{'model_id':self.mid}})
        stop.assert_called_once_with('test-qwen')
        old.assert_not_called()

    def test_unresponsive_owned_engine_retains_stop_button(self):
        self.app.switch_engine(self.mid,'vLLM')
        backend={'online':False,'models':[],'service':{'managed':True,'uid':'test-qwen'}}
        state=runtime_status(self.model,{'vllm':backend},self.app.config['profiles'],[])
        self.assertTrue(state['can_stop'])
        self.assertFalse(state['can_start'])
        self.app.backends['vllm']=backend
        with self.assertRaisesRegex(ValueError,'停止'):
            self.app.switch_engine(self.mid,'Transformers')

    def test_preview_describes_actual_vllm_endpoint(self):
        self.app.switch_engine(self.mid,'vLLM')
        payload=adapters.launch_payload(self.app.config['profiles'][self.mid],self.path)
        self.assertEqual(payload['worker_ip'],'127.0.0.1:19978')
        self.assertEqual(payload['model_uid'],'test-qwen')
        self.assertEqual(payload['model_engine'],'vLLM')
        self.assertEqual(payload['kv_cache_memory_bytes'],1024**3)
        self.assertTrue(payload['language_model_only'])

    def test_status_does_not_boot_idle_wsl(self):
        with patch('adapters.probe',side_effect=RuntimeError('offline')),patch.object(self.app.vllm,'call') as call:
            self.app.vllm.status()
        call.assert_not_called()

    def test_status_uses_original_authenticated_endpoint_and_filters_engine(self):
        models=[{'id':'a','model_engine':'vLLM'},{'id':'b','model_engine':'Transformers'}]
        with patch.object(self.app.vllm,'api_key',return_value='fixture-key'), patch('adapters.probe',return_value={'models':models}) as probe:
            state=self.app.vllm.status()
        probe.assert_called_once_with('xinference','http://127.0.0.1:9997','fixture-key')
        self.assertEqual([m['id'] for m in state['models']],['a'])

    def test_transformers_payload_pins_windows_worker(self):
        payload=adapters.launch_payload(self.profile,self.path)
        self.assertEqual(payload['worker_ip'],'127.0.0.1:19977')
        self.assertEqual(payload['model_uid'],'test-qwen')

    def test_vllm_stop_unloads_only_requested_uid(self):
        with patch.object(self.app.vllm,'status',return_value={'online':True,'models':[{'id':'test-qwen'}]}), patch.object(self.app.vllm,'api_key',return_value='admin-fixture'), patch('adapters.unload') as unload:
            self.app.vllm.stop('test-qwen')
        unload.assert_called_once_with('http://127.0.0.1:9997','test-qwen',api_key='admin-fixture')

if __name__=='__main__':
    unittest.main()
