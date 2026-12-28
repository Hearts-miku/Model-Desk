import importlib.util
from pathlib import Path
import sys
import types
import unittest
import tempfile
from unittest.mock import Mock, patch

class WorkflowLifecycleTests(unittest.TestCase):
    def setUp(self):
        routes=types.SimpleNamespace(get=lambda path: lambda f:f)
        executor=type('Executor',(),{'execute':lambda self,*a,**kw:None})
        mm=types.ModuleType('comfy.model_management')
        mm.unload_model_and_clones=Mock(); mm.soft_empty_cache=Mock()
        mm.load_models_gpu=Mock(); mm.current_loaded_models=[]
        self.mm=mm
        fake={'comfy':types.ModuleType('comfy'),'comfy.model_management':mm,
              'aiohttp':types.SimpleNamespace(web=types.SimpleNamespace(json_response=lambda x:x)),
              'server':types.SimpleNamespace(PromptServer=types.SimpleNamespace(instance=types.SimpleNamespace(routes=routes))),
              'folder_paths':types.ModuleType('folder_paths'),
              'execution':types.SimpleNamespace(PromptExecutor=executor)}
        with patch.dict(sys.modules,fake):
            spec=importlib.util.spec_from_file_location('control_under_test',Path(__file__).parents[1]/'comfy_control.py')
            self.mod=importlib.util.module_from_spec(spec);spec.loader.exec_module(self.mod)
        self.executor=executor()
        self.model=types.SimpleNamespace(clone_base_uuid='ltx')
        # Weak-referenceable model patcher.
        self.model=type('Patcher',(),{'clone_base_uuid':'ltx'})()
        self.names = {'ltx-transformer.safetensors'}
        self.mod._catalog = lambda: {'ltx': self.names}
        self.key=frozenset({('unet_name','ltx-transformer.safetensors')})
        self.cache=types.SimpleNamespace(cache={self.key:types.SimpleNamespace(outputs=[[self.model]]),'unrelated':'keep'},subcaches={},used_generation={self.key:1},timestamps={self.key:2},children={})
        self.executor.caches=types.SimpleNamespace(outputs=self.cache)

    def test_workflow_observed_and_stop_evicts_only_ltx(self):
        self.executor.execute({})
        self.assertEqual([r() for r in self.mod._observed['ltx']],[self.model])
        self.mod.ModelDeskUnload().run('ltx')
        self.mm.unload_model_and_clones.assert_called_once_with(self.model, unload_additional_models=False)
        self.assertEqual(self.cache.cache,{'unrelated':'keep'})
        self.assertFalse(self.cache.used_generation)
        self.assertFalse(self.mod._observed)

    def test_gpu_residency_and_shared_protection(self):
        self.model.loaded_size = lambda: 4096
        device = types.SimpleNamespace(type='cpu')
        self.mm.current_loaded_models = [types.SimpleNamespace(model=self.model, device=device)]
        self.assertEqual(self.mod._gpu_size(self.model), 0)
        device.type = 'cuda'
        self.assertEqual(self.mod._gpu_size(self.model), 4096)
        self.executor.execute({})
        self.mod._models['other'] = [self.model]
        self.mod.ModelDeskUnload().run('ltx')
        self.mm.unload_model_and_clones.assert_not_called()

    def test_nested_cache_and_dead_references(self):
        parent=types.SimpleNamespace(cache={},subcaches={'sub':self.cache})
        self.assertEqual(list(self.mod._cache_patchers(parent, self.names)),[self.model])
        self.mod._evict(parent, self.names)
        self.assertEqual(self.cache.cache,{'unrelated':'keep'})

    def test_ltx_preload_keeps_dynamic_weights_without_full_copy(self):
        self.mm.load_models_gpu = Mock()
        model = Mock(clone_base_uuid='main')
        model.get_non_dynamic_delegate.side_effect = AssertionError('Must not duplicate LTX weights')
        clip = types.SimpleNamespace(patcher=model)
        self.mod.ModelDeskPreload().run('ltx', model, clip, clip,
                                        audio_vae=clip, upscale_model=model)
        self.mm.load_models_gpu.assert_called_once_with([model]*5, force_full_load=False)
        model.get_non_dynamic_delegate.assert_not_called()

    def test_ltx_recipe_preserves_two_distinct_vaes(self):
        from model_control import comfy_prompt,runtime_status
        roles=['视频生成主模型','文本编码器','视频 VAE','音频 VAE','空间超分模型']
        model={'id':'ltx','name':'LTX-2.5 Distilled','backend':'comfyui','complete':True,'missing':False,'components':[{'role':r,'path':str(i)+'.safetensors'} for i,r in enumerate(roles)]}
        graph=comfy_prompt(model)
        self.assertNotEqual(graph['vae']['inputs']['vae_name'],graph['audio']['inputs']['vae_name'])
        self.assertEqual(len(graph['start']['inputs']),6)
        state=runtime_status(model,{'comfyui':{'online':True,'model_control':True,'managed_models':[{'id':'ltx','gpu_bytes':1024}]}},{},[])
        self.assertTrue(state['can_stop']); self.assertFalse(state['can_start'])

    def test_qwen_preload_reuses_loader_patchers_and_allows_dynamic_residency(self):
        self.mm.load_models_gpu = Mock()
        patchers = [Mock(clone_base_uuid=str(i)) for i in range(3)]
        for p in patchers:
            p.get_non_dynamic_delegate.side_effect = AssertionError('Must not reconstruct weights')
            p.loaded_size.return_value = 0
        self.mod.ModelDeskPreload().run('qwen', patchers[0],
            types.SimpleNamespace(patcher=patchers[1]), types.SimpleNamespace(patcher=patchers[2]))
        self.mm.load_models_gpu.assert_called_once_with(patchers, force_full_load=False)
        self.assertEqual(self.mod._models['qwen'], patchers)
        self.mod.ModelDeskUnload().run('qwen')
        self.assertEqual(self.mm.unload_model_and_clones.call_count, 3)

    def test_stage_policy_is_scoped_to_measured_generation(self):
        graph={'m':{'class_type':'UNETLoader','inputs':{'unet_name':'qwen_image_2.1_bf16.safetensors'}}}
        self.assertTrue(self.mod._stage_enabled(graph))
        graph['p']={'class_type':'ModelDeskPreload'}
        self.assertFalse(self.mod._stage_enabled(graph))
        self.assertFalse(self.mod._stage_enabled({'m':{'class_type':'UNETLoader','inputs':{'unet_name':'other'}}}))

    def test_stage_release_preserves_dependencies_and_unrelated_models(self):
        def patcher(name, dependencies=()):
            return types.SimpleNamespace(clone_base_uuid=name, model_patches_models=lambda:list(dependencies))
        encoder=patcher('encoder'); dependency=patcher('dependency'); model=patcher('model',[dependency]); other=patcher('other')
        self.mod._stage_local.ids={'encoder','dependency'}
        self.mm.current_loaded_models=[types.SimpleNamespace(model=p) for p in [encoder,dependency,other]]
        self.mod._load_models_staged([model],memory_required=123)
        self.mm.unload_model_and_clones.assert_called_once_with(encoder,unload_additional_models=False)
        self.mod._original_load_models_gpu.assert_called_once_with([model],memory_required=123)

    def test_stage_state_restored_when_execution_fails(self):
        self.mod._stage_local.ids={'previous'}
        self.mod._original_execute=Mock(side_effect=RuntimeError('sample failed'))
        with self.assertRaises(RuntimeError):self.executor.execute({})
        self.assertEqual(self.mod._stage_local.ids,{'previous'})

    def test_qos_preserves_other_bits_and_restores_after_exception(self):
        states=[]
        def get_state(handle,kind,pointer,size):
            pointer._obj.ControlMask=4;pointer._obj.StateMask=5
            return 1
        def set_state(handle,kind,pointer,size):
            states.append((pointer._obj.ControlMask,pointer._obj.StateMask));return 1
        api=types.SimpleNamespace(GetCurrentThread=lambda:1,GetThreadInformation=get_state,SetThreadInformation=set_state)
        with patch.object(self.mod.sys,'platform','win32'),patch.object(self.mod,'_qos_api',return_value=api):
            with self.assertRaises(RuntimeError):
                with self.mod._high_qos():raise RuntimeError('sample failed')
        self.assertEqual(states,[(5,4),(4,5)])

    def test_qos_unavailable_does_not_break_generation(self):
        with patch.object(self.mod.sys,'platform','win32'),patch.object(self.mod,'_qos_api',side_effect=OSError('unavailable')):
            with self.assertLogs(level='WARNING'):
                with self.mod._high_qos():pass

    def test_performance_config_modes_and_invalid_fallback(self):
        with tempfile.TemporaryDirectory() as directory:
            p=Path(directory)/'performance.json'
            self.assertEqual(self.mod._qwen_mode(p),'speed')
            for mode in ('standard','speed','low_memory'):
                p.write_text('{"qwen_mode":"'+mode+'"}')
                self.assertEqual(self.mod._qwen_mode(p),mode)
            p.write_text('{"qwen_mode":"unknown"}')
            with self.assertLogs(level='WARNING'):
                self.assertEqual(self.mod._qwen_mode(p),'standard')

    def test_speed_and_memory_modes_are_not_combined(self):
        from contextlib import nullcontext
        graph={'m':{'class_type':'UNETLoader','inputs':{'unet_name':'qwen_image_2.1_bf16.safetensors'}}}
        for mode in ('standard','speed','low_memory'):
            observed=[]
            self.mod._original_execute=lambda *a,**kw:observed.append(self.mod._stage_local.ids)
            with patch.object(self.mod,'_qwen_mode',return_value=mode),patch.object(self.mod,'_high_qos',return_value=nullcontext()) as qos:
                self.executor.execute(graph)
            self.assertEqual(observed,[set() if mode=='low_memory' else None])
            self.assertEqual(qos.call_count,1 if mode=='speed' else 0)
            self.assertIsNone(self.mod._stage_local.ids)

    def test_ltx_memory_mode_is_optional_and_mixed_models_are_excluded(self):
        graph={'m':{'class_type':'UNETLoader','inputs':{'unet_name':'ltx-2.5-22b-distilled-transformer-bf16.safetensors'}}}
        self.assertTrue(self.mod._ltx_generation(graph))
        observed=[]
        self.mod._original_execute=lambda *a,**kw:observed.append(self.mod._stage_local.ids)
        with patch.object(self.mod,'_ltx_mode',return_value='low_memory'),patch.object(self.mod,'_high_qos') as qos:
            self.executor.execute(graph)
        self.assertEqual(observed,[set()]);qos.assert_not_called()
        graph['q']={'class_type':'UNETLoader','inputs':{'unet_name':'qwen_image_2.1_bf16.safetensors'}}
        self.assertFalse(self.mod._ltx_generation(graph));self.assertFalse(self.mod._stage_enabled(graph))
        with tempfile.TemporaryDirectory() as directory:
            self.assertEqual(self.mod._ltx_mode(Path(directory)/'missing.json'),'standard')

