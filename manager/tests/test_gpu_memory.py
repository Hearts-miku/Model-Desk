from copy import deepcopy
import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch

from app import App
from gpu_memory import GIB, memory_budget, check_load_budget
from core import scan
from fixtures import uma_sample, write_qwen_suite


class MemoryBudgetTests(unittest.TestCase):
    def test_two_models_share_one_system_commit_floor(self):
        s=uma_sample()
        s['system_memory']['commit_available_bytes']=76*GIB
        self.assertIsNone(check_load_budget(s,10,8,16,commit_gib=30,
                                           commit_includes_gpu_reserve=True))
        # First model consumes 30 GiB, not 30 + the global 16 GiB floor.
        s['system_memory']['commit_available_bytes']-=30*GIB
        self.assertIsNone(check_load_budget(s,10,8,16,commit_gib=30,
                                           commit_includes_gpu_reserve=True))
        s['system_memory']['commit_available_bytes']-=GIB
        self.assertIn('提交内存',check_load_budget(s,10,8,16,commit_gib=30,
                                                commit_includes_gpu_reserve=True))

    def test_admission_waits_for_new_sample_and_honors_stop(self):
        with tempfile.TemporaryDirectory() as root:
            app=App(Path(root));app.telemetry.sample=uma_sample()
            def refresh(_):
                import time
                app.telemetry.sample['ts']=time.time()+1
                return False
            with patch.object(app.stop,'wait',side_effect=refresh) as wait:
                app.wait_for_admission_sample()
                wait.assert_called_once()
            app.telemetry.sample['ts']=0
            with patch.object(app.stop,'wait',return_value=True):
                with self.assertRaisesRegex(RuntimeError,'退出'):
                    app.wait_for_admission_sample()

    def test_shared_budget_does_not_double_count_system_used_memory(self):
        b = memory_budget(uma_sample())
        self.assertEqual(b['shared_available_bytes']/GIB, 32)
        self.assertEqual(b['available_bytes']/GIB, 92)
        self.assertEqual(b['total_bytes']/GIB, 110.5)

    def test_model_larger_than_dedicated_is_allowed(self):
        self.assertIsNone(check_load_budget(uma_sample(), 80, 8))

    def test_gpu_reserve_is_applied_after_system_reserve(self):
        self.assertIsNone(check_load_budget(uma_sample(), 84, 8))
        self.assertIn('等待', check_load_budget(uma_sample(), 85, 8))

    def test_model_host_memory_reduces_shared_gpu_capacity(self):
        sample = uma_sample()
        self.assertIsNone(check_load_budget(sample, 80, 8, host_loading_gib=4))
        self.assertIn('GPU 安全可用 87.0 GiB', check_load_budget(sample, 80, 8, host_loading_gib=5))
        sample['system_memory']['available_bytes'] = 19*GIB
        self.assertIn('等待物理内存', check_load_budget(sample, 10, 8, host_loading_gib=4))

    def test_system_pressure_waits_even_with_empty_dedicated_memory(self):
        s=uma_sample();s['system_memory']['available_bytes']=15*GIB
        self.assertIn('系统保留 16', check_load_budget(s, 10, 8))

    def test_shared_limit_and_occupancy_bound_borrowing(self):
        s=uma_sample();s['gpus'][0]['shared_used_bytes']=58*GIB
        self.assertEqual(memory_budget(s)['shared_available_bytes'],2*GIB)
        self.assertLessEqual(memory_budget(s)['available_bytes'],62*GIB)

    def test_driver_budget_is_not_reported_as_global_free(self):
        s=uma_sample();s['gpus'][0]['driver_budget_bytes']=70*GIB
        self.assertEqual(memory_budget(s)['available_bytes'],70.5*GIB)
        self.assertEqual(memory_budget(s)['total_bytes'],77*GIB)

    def test_driver_borrowing_is_capped_and_respects_physical_headroom(self):
        s=uma_sample();s['gpus'][0]['driver_budget_bytes']=90*GIB
        self.assertEqual(memory_budget(s)['available_bytes'],91.5*GIB)
        self.assertEqual(memory_budget(s)['total_bytes'],98*GIB)
        s['system_memory']['available_bytes']=20*GIB
        self.assertEqual(memory_budget(s)['available_bytes'],64*GIB)
        s['system_memory']['available_bytes']=15*GIB
        self.assertEqual(memory_budget(s)['available_bytes'],0)

    def test_zero_driver_budget_does_not_invent_capacity(self):
        s=uma_sample();s['gpus'][0]['driver_budget_bytes']=0
        self.assertEqual(memory_budget(s)['available_bytes'],0)
        self.assertEqual(memory_budget(s)['total_bytes'],0)

    def test_global_dedicated_counter_can_reduce_free(self):
        s=uma_sample();s['gpus'][0]['dxgi_dedicated_used_bytes']=20*GIB
        self.assertEqual(memory_budget(s)['available_bytes'],74.5*GIB)

    def test_missing_shared_usage_falls_back_without_invented_zero(self):
        s=uma_sample();s['gpus'][0]['shared_used_bytes']=None
        self.assertEqual(memory_budget(s)['mode'],'dedicated_only')
        self.assertEqual(memory_budget(s)['available_bytes'],60*GIB)
        with self.assertRaisesRegex(ValueError,'总配额'):
            check_load_budget(s,80,8)

    def test_missing_system_reading_blocks_uma(self):
        s=uma_sample();s.pop('system_memory')
        with self.assertRaisesRegex(ValueError,'读数'):
            check_load_budget(s,10,8)

    def test_dgpu_does_not_count_shared_as_vram(self):
        s=uma_sample();s['gpus'][0]['is_uma']=False
        self.assertEqual(memory_budget(s)['available_bytes'],60*GIB)

    def test_stale_and_excessive_loads_are_rejected(self):
        s=uma_sample();s['ts']=0
        with self.assertRaisesRegex(ValueError,'读数'):check_load_budget(s,10,8)
        with self.assertRaisesRegex(ValueError,'总配额'):check_load_budget(uma_sample(),110,8)

    def test_settings_migrate_and_validate(self):
        with tempfile.TemporaryDirectory() as tmp:
            app=App(Path(tmp));self.assertEqual(app.config['reserve_system_gib'],16)
            for value in [0, 65, float('nan'), float('inf')]:
                with self.assertRaises(ValueError):app.save_settings({'reserve_system_gib':value})
            settings=deepcopy(app.config);settings['reserve_system_gib']=20
            app.save_settings(settings)
            self.assertEqual(App(Path(tmp)).config['reserve_system_gib'],20)
            settings.pop('reserve_system_gib');app.save_settings(settings)
            self.assertEqual(app.config['reserve_system_gib'],20)

    def test_comfy_start_uses_shared_budget_and_blocks_pressure(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            write_qwen_suite(root, body=b'test')
            model=scan(root)[0][0];model['bytes']=70*GIB
            app=App(root);app.store.replace_inventory([model]);app.telemetry.sample=uma_sample()
            live={'online':True,'managed_models':[]}
            with patch.object(app,'check_backend',return_value=live),patch('adapters.probe',return_value=live),patch('app.run_comfy',return_value={'ok':True}) as run,patch.object(app.stop,'wait'):
                jid=app.enqueue('model_start',{'model_id':model['id']});job=app.store.claim()
                self.assertEqual(app.execute(job),{'ok':True});run.assert_called_once()
                run.reset_mock();app.telemetry.sample['system_memory']['available_bytes']=10*GIB
                self.assertIsNone(app.execute(job));run.assert_not_called()

