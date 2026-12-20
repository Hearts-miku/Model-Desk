import tempfile
import json
import unittest
from pathlib import Path
from unittest.mock import patch
from app import App
from core import scan
from adapters import launch_payload
from model_control import runtime_status
from model_budget import estimate_model
import llamacpp_backend

class LlamaTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name)
        self.file=self.root/'shared/llm/model/model.gguf';self.file.parent.mkdir(parents=True)
        self.file.write_bytes(b'GGUFtest')
        self.app=App(self.root);models=scan(self.root)[0]
        self.app.store.replace_inventory(models);self.model=models[0]
        self.profile={'uid':'qwen-gguf','parameters':{'model_type':'LLM','model_name':'qwen3.8',
            'model_engine':'llama.cpp','model_format':'ggufv2','quantization':'Q4_K_M',
            'model_size_in_billions':27,'context_length':4096,'request_limits':1,'n_gpu_layers':48}}
    def tearDown(self):self.tmp.cleanup()
    def test_payload_maps_context_and_local_worker(self):
        p=self.app.prepare_profile(self.model['id'],self.profile)
        payload=launch_payload(p,self.file)
        self.assertEqual(payload['worker_ip'],'127.0.0.1:19982')
        self.assertEqual(payload['n_ctx'],4096)
        self.assertEqual(payload['n_parallel'],1)
        self.assertEqual(payload['model_path'],str(self.file))
        self.assertNotIn('context_length',payload)
        self.assertEqual(payload['cache_ram_mib'],0)
        self.assertTrue(payload['cache_ram_explicit'])
        self.assertFalse(payload['cache_idle_slots'])

    def test_qwen4_parallel_preserves_context_per_slot(self):
        parameters = self.profile['parameters']
        parameters.update(model_name='qwen4-35b-a3b', quantization='UD-Q4_K_M',
                          model_size_in_billions=35, context_length=131072)
        single = self.app.prepare_profile(self.model['id'], self.profile)
        parameters['request_limits'] = 2
        double = self.app.prepare_profile(self.model['id'], self.profile)
        payload = launch_payload(double, self.file)
        self.assertEqual((payload['request_limits'], payload['n_parallel'], payload['n_ctx']),
                         (2, 2, 262144))
        self.assertAlmostEqual(double['memory_estimate']['cache_gib'],
                               2 * single['memory_estimate']['cache_gib'], places=3)

    def test_parallel_limits_are_specific_to_qwen4_ud(self):
        for name, quantization, parallel, maximum in (
            ('qwen3.8', 'Q4_K_M', 2, 1),
            ('qwen4-35b-a3b', 'Q4_K_M', 2, 1),
            ('qwen4-35b-a3b', 'UD-Q4_K_M', 3, 2),
        ):
            with self.subTest(name=name, quantization=quantization, parallel=parallel):
                self.profile['parameters'].update(model_name=name, quantization=quantization,
                                                  request_limits=parallel)
                with self.assertRaisesRegex(ValueError, f'并发上限为 {maximum}'):
                    self.app.prepare_profile(self.model['id'], self.profile)

    def test_invalid_engine_cannot_load_gguf(self):
        self.profile['parameters'].update(model_engine='Transformers',model_format='pytorch')
        self.profile['parameters'].pop('n_gpu_layers')
        with self.assertRaises(ValueError):self.app.prepare_profile(self.model['id'],self.profile)
    def test_q8_kv_payload_and_hybrid_budget(self):
        cfg={'num_hidden_layers':64,'num_key_value_heads':4,'head_dim':256,'dtype':'bfloat16',
            'layer_types':['linear_attention']*48+['full_attention']*16,
            'linear_num_value_heads':48,'linear_key_head_dim':128,'linear_value_head_dim':128,
            'linear_num_key_heads':16,'linear_conv_kernel_dim':4}
        (self.file.parent/'config.json').write_text(json.dumps({'text_config':cfg}))
        p=self.profile['parameters'];p.update(context_length=131072,n_gpu_layers=65)
        f16=estimate_model(self.root,self.model,p)
        p['kv_cache_type']='q8_0'
        q8=estimate_model(self.root,self.model,p)
        self.assertAlmostEqual(f16['cache_gib']-q8['cache_gib'],3.75,places=3)
        self.assertGreater(q8['cache_gib'],4.25) # recurrent states are not quantized
        payload=launch_payload(self.profile,self.file)
        self.assertEqual((payload['cache_type_k'],payload['cache_type_v'],payload['flash_attn_type']),(8,8,1))
    def test_runtime_matches_shared_xinference_uid(self):
        state=runtime_status(self.model,{'xinference':{'online':True,'models':[{'id':'qwen-gguf'}]}},{self.model['id']:self.profile},[])
        self.assertEqual(state['state'],'running');self.assertTrue(state['can_stop'])
        self.assertIn('llama.cpp',state['label'])
    def test_load_routes_to_owned_worker(self):
        p=self.app.prepare_profile(self.model['id'],self.profile)
        self.app.config['profiles'][self.model['id']]=p
        with patch('app.check_load_budget',return_value=None) as gpu_budget,patch('app.check_commit_budget',return_value=None) as commit_budget,patch('adapters.probe',side_effect=[{'models':[]},{'models':[{'id':'qwen-gguf'}]}]),patch.object(self.app,'backend_key',return_value='test'),patch.object(self.app,'management_key',return_value='test'),patch('llamacpp_backend.launch',return_value={}) as load:
            self.app.store.create_job('load',{'model_id':self.model['id']})
            result=self.app.execute(self.app.store.claim())
        self.assertTrue(result['verified_in_model_list']);load.assert_called_once()
        self.assertEqual(gpu_budget.call_args.kwargs['gpu_included_headroom_gib'],4)
        self.assertEqual(gpu_budget.call_args.kwargs['host_loading_gib'],p['memory_estimate']['host_loading_gib'])
        self.assertEqual(commit_budget.call_args.args[1:],(p['memory_estimate']['commit_gib'],16))

    def test_second_uid_reuses_worker_and_gets_its_own_loading_budget(self):
        profile = self.app.prepare_profile(self.model['id'], self.profile)
        endpoint = 'http://127.0.0.1:9997'
        existing = {'id': 'another-llm', 'model_engine': 'llama.cpp'}
        with patch('adapters.probe', return_value={'models': [existing]}), \
             patch('llamacpp_backend.control') as control, \
             patch('adapters.request', side_effect=[[{'work-ip': llamacpp_backend.WORKER}],
                                                    {'model_uid': profile['uid']}]) as request:
            result = llamacpp_backend.launch(self.root, endpoint, profile, self.file, 'test', system_reserve_gib=12)
        self.assertEqual(result, {'model_uid': profile['uid']})
        control.assert_called_once_with(self.root.resolve(), 'start')
        _, route, method, payload = request.call_args.args
        self.assertEqual((route, method), ('/v1/models', 'POST'))
        self.assertEqual(payload['model_uid'], profile['uid'])
        estimate = profile['memory_estimate']
        self.assertEqual(payload['modeldesk_loading_memory'], {
            'physical_gib': 12 + estimate['host_loading_gib'],
            'commit_gib': 16 + estimate['commit_gib'],
        })

    def test_same_uid_is_rejected_before_dispatch(self):
        profile = self.app.prepare_profile(self.model['id'], self.profile)
        with patch('adapters.probe', return_value={'models': [{'id': profile['uid']}]}), \
             patch('llamacpp_backend.control') as control:
            with self.assertRaisesRegex(ValueError, 'UID 已在后端运行'):
                llamacpp_backend.launch(self.root, 'http://127.0.0.1:9997', profile, self.file, 'test')
        control.assert_not_called()
