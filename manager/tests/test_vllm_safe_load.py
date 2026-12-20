import unittest
from vllm_load_guard import unsafe
from vllm_shard_patch import OLD, NEW
class SafeLoadTests(unittest.TestCase):
    def test_memory_thresholds(self):
        cases = (
            ('physical_below_threshold', 23.9, 100, True),
            ('commit_below_threshold', 50, 31.9, True),
            ('exact_safe_boundary', 24, 32, False),
        )
        for name, physical, commit, expected in cases:
            with self.subTest(scenario=name):
                sample = {'physical_free_gib': physical, 'commit_free_gib': commit}
                self.assertEqual(bool(unsafe(sample)), expected)

    def test_patch_sync_precedes_advice_and_drops_tensor(self):
        self.assertIn('del param',NEW)
        self.assertLess(NEW.index('torch.cuda.synchronize()'),NEW.index('os.posix_fadvise'))
        self.assertIn('safetensors_load_strategy == "lazy"',NEW)
