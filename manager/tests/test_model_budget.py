import json
from pathlib import Path
import tempfile
import unittest
from model_budget import estimate_model, LTX_CALIBRATED_COMPONENTS
from gpu_memory import check_commit_budget, check_load_budget, GIB
from fixtures import uma_sample


class EstimateTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name)
        self.model={'path':'model','bytes':67*GIB,'type':'llm'}
        (self.root/'model').mkdir()
        self.cfg={'num_hidden_layers':40,'num_key_value_heads':2,'num_attention_heads':16,
                  'head_dim':256,'dtype':'bfloat16','max_position_embeddings':262144,
                  'layer_types':['linear_attention']*30+['full_attention']*10,
                  'linear_num_value_heads':32,'linear_num_key_heads':16,'linear_key_head_dim':128,
                  'linear_value_head_dim':128,'linear_conv_kernel_dim':4}
        (self.root/'model/config.json').write_text(json.dumps({'text_config':self.cfg}))
    def tearDown(self):self.tmp.cleanup()
    def test_hybrid_cache_128k_and_context_growth(self):
        a=estimate_model(self.root,self.model,{'context_length':16384})
        b=estimate_model(self.root,self.model,{'context_length':131072})
        self.assertEqual(b['mode'],'config_kv')
        self.assertAlmostEqual(b['cache_gib']-a['cache_gib'],2.1875,places=3)
        self.assertGreater(b['gpu_gib'],a['gpu_gib'])
        self.assertGreater(b['commit_gib'],b['gpu_gib'])
    def test_replicas_and_concurrency(self):
        a=estimate_model(self.root,self.model,{'context_length':131072})
        b=estimate_model(self.root,self.model,{'context_length':131072,'replica':2,'request_limits':2})
        self.assertAlmostEqual(b['cache_gib'],4*a['cache_gib'],places=2)
        self.assertEqual(b['weights_gib'],2*a['weights_gib'])
    def test_missing_config_uses_context_scaled_fallback(self):
        (self.root/'model/config.json').unlink()
        b=estimate_model(self.root,self.model,{'context_length':65536})
        self.assertEqual(b['mode'],'fallback');self.assertEqual(b['cache_gib'],8)
    def test_unsafe_path_rejected(self):
        with self.assertRaises(ValueError):estimate_model(self.root,{**self.model,'path':'../outside'})
    def test_commit_exhaustion_blocks_even_when_gpu_has_space(self):
        s=uma_sample();s['system_memory']['commit_available_bytes']=30*GIB
        self.assertIn('提交内存',check_load_budget(s,20,8,16,commit_gib=24))
        s['system_memory']['commit_available_bytes']=48*GIB
        self.assertIsNone(check_load_budget(s,20,8,16,commit_gib=24))
    def test_commit_unknown_and_stale_block(self):
        s=uma_sample();s['system_memory'].pop('commit_available_bytes')
        with self.assertRaisesRegex(ValueError,'提交'):check_commit_budget(s,10)
        s=uma_sample();s['ts']=0
        with self.assertRaisesRegex(ValueError,'提交'):check_commit_budget(s,10)

    def ltx_model(self):
        return {'path':'model', 'type':'video', 'backend':'comfyui',
                'complete':True, 'quantization':'BF16',
                'bytes':sum(LTX_CALIBRATED_COMPONENTS.values()),
                'components':[{'name':n,'bytes':b,'missing':False}
                              for n,b in LTX_CALIBRATED_COMPONENTS.items()]}

    def test_ltx_calibration_and_admission_boundary(self):
        e=estimate_model(self.root,self.ltx_model())
        self.assertEqual(e['mode'],'ltx_dynamic_measured')
        self.assertEqual(e['commit_gib'],74)
        s=uma_sample()
        # Separate GPU capacity remains ample; test commit threshold exactly.
        s['gpus'][0].update(total_bytes=128*GIB,free_bytes=120*GIB)
        def check():
            return check_load_budget(s,20,8,16,e['commit_gib'],
                                     commit_includes_gpu_reserve=e['commit_includes_gpu_reserve'])
        s['system_memory']['commit_available_bytes']=90*GIB
        self.assertIsNone(check())
        s['system_memory']['commit_available_bytes']=89.9*GIB
        self.assertIn('需要 90.0 GiB',check())
        s['system_memory']['commit_available_bytes']=90*GIB
        self.assertIn('提交内存',check_load_budget(s,20,8,16,79.5))
        # Commit calibration does not bypass the independent GPU check.
        with self.assertRaises(ValueError):
            check_load_budget(s,200,8,16,74,commit_includes_gpu_reserve=True)

    def test_ltx_unverified_variants_use_generic_budget(self):
        for change in ('size','missing','extra','precision','parameters'):
            with self.subTest(change=change):
                m=self.ltx_model();p=None
                if change=='size':m['components'][0]['bytes']+=1
                if change=='missing':m['components'][0]['missing']=True
                if change=='extra':m['components'].append({'name':'adapter','bytes':1})
                if change=='precision':m['quantization']='FP8'
                if change=='parameters':p={'replica':2}
                e=estimate_model(self.root,m,p)
                self.assertEqual(e['mode'],'weight_only')
                self.assertFalse(e.get('commit_includes_gpu_reserve',False))
                self.assertNotIn('gpu_included_headroom_gib',e)

    def test_ltx_gpu_headroom_boundary_and_user_reserve(self):
        e=estimate_model(self.root,self.ltx_model())
        s=uma_sample()
        # No shared borrowing in this fixture: isolate the GPU threshold.
        s['gpus'][0].update(is_uma=False,total_bytes=100*GIB,free_bytes=74.3*GIB)
        def check(reserve=8):
            return check_load_budget(s,e['gpu_gib'],reserve,16,e['commit_gib'],
                commit_includes_gpu_reserve=True,
                gpu_included_headroom_gib=e['gpu_included_headroom_gib'])
        self.assertIsNone(check())
        s['gpus'][0]['free_bytes']=74.29*GIB
        self.assertIn('需要 74.3 GiB',check())
        s['gpus'][0]['free_bytes']=74*GIB
        self.assertIsNone(check(2))  # The calibrated floor cannot be reduced.
        self.assertIn('需要 82.3 GiB',check(16))
        s['gpus'][0]['free_bytes']=90*GIB
        s['system_memory']['commit_available_bytes']=89*GIB
        self.assertIn('提交内存',check())
        s['system_memory']['commit_available_bytes']=140*GIB
        s['system_memory']['available_bytes']=15*GIB
        self.assertIn('GPU 安全可用 0.0',check())

    def test_invalid_included_gpu_headroom_rejected(self):
        for margin in (-1,75,float('nan')):
            with self.assertRaises(ValueError):
                check_load_budget(uma_sample(),74,8,gpu_included_headroom_gib=margin)

    def test_llama_runtime_overlaps_global_gpu_reserve(self):
        e=estimate_model(self.root,self.model,{'model_engine':'llama.cpp','n_gpu_layers':65})
        self.assertEqual(e['gpu_included_headroom_gib'],4)
        s=uma_sample()
        s['gpus'][0].update(is_uma=False,total_bytes=200*GIB,
                            free_bytes=(e['gpu_gib']+4)*GIB)
        def check(reserve=8):
            return check_load_budget(s,e['gpu_gib'],reserve,12,
                gpu_included_headroom_gib=e['gpu_included_headroom_gib'])
        self.assertIsNone(check())
        s['gpus'][0]['free_bytes']-=0.1*GIB
        self.assertIn('等待',check())
        s['gpus'][0]['free_bytes']=e['gpu_gib']*GIB
        self.assertIsNone(check(2))
        self.assertIn('等待',check(16))

    def test_qwen4_ngram_table_moves_weight_budget_to_cpu(self):
        shard_bytes = 11520258240
        model = dict(self.model, bytes=35184587040, quantization='UD-Q4_K_M', files=[{
            'path': 'shared/llm/Qwen4-35B-A3B-UD-Q4_K_M-00002-of-00002.gguf', 'bytes': shard_bytes,
        }])
        params = {'model_engine': 'llama.cpp', 'model_name': 'qwen4-35b-a3b', 'n_gpu_layers': 41,
                  'context_length': 1048576}
        default = estimate_model(self.root, model, dict(params, ngram_table_placement='auto'))
        offloaded = estimate_model(self.root, model, dict(params, ngram_table_cpu=True))
        on_gpu = estimate_model(self.root, model, dict(params, ngram_table_placement='gpu'))
        self.assertEqual(default['gpu_gib'], offloaded['gpu_gib'])
        self.assertAlmostEqual(on_gpu['gpu_gib'] - offloaded['gpu_gib'], shard_bytes/GIB, delta=0.1)
        self.assertEqual(offloaded['host_loading_gib'], default['host_loading_gib'])
        self.assertEqual(on_gpu['host_loading_gib'], offloaded['host_loading_gib'])
        self.assertAlmostEqual(on_gpu['commit_gib'] - offloaded['commit_gib'], shard_bytes/GIB, delta=0.1)
        self.assertEqual(offloaded['cache_gib'], 25.1)
