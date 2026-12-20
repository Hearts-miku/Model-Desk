import unittest
from vllm_backend import check_host_memory, check_cache_disk, GIB

class MemoryChecks(unittest.TestCase):
    def test_checkpoint_larger_than_host_ram_can_stream(self):
        files = [{'name':f'{i}.safetensors','size':4*GIB} for i in range(17)]
        self.assertEqual(check_host_memory(files, {'memory_kib':62*GIB//1024,'memory_available_kib':40*GIB//1024}),10*GIB)

    def test_available_not_total_controls_staging(self):
        with self.assertRaisesRegex(ValueError, '可用主存不足'):
            check_host_memory([{'name':'a.safetensors','size':4*GIB}], {'memory_kib':108*GIB//1024,'memory_available_kib':9*GIB//1024})

    def test_missing_available_fails_closed(self):
        with self.assertRaisesRegex(ValueError, '无法读取'):
            check_host_memory([], {'memory_kib':108*GIB//1024})

    def test_disk_shortfall_is_explicit(self):
        with self.assertRaisesRegex(ValueError, '尚缺 15.00 GiB'):
            check_cache_disk(67*GIB,60*GIB)
        check_cache_disk(67*GIB,75*GIB)
