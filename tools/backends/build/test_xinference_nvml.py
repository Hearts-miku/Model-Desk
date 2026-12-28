"""Run with tools/backends/xinference/env/python.exe after applying the patch."""
import os
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import pynvml
from xinference import device_utils


class NvidiaSamplingTest(unittest.TestCase):
    def setUp(self):
        self.names = ["GPU A", "NVIDIA NPU", "GPU B"]
        self.enterContext(patch.dict(os.environ, CUDA_VISIBLE_DEVICES=""))
        self.enterContext(patch.multiple(
            pynvml,
            nvmlInit=lambda: None,
            nvmlShutdown=lambda: None,
            nvmlDeviceGetCount=lambda: len(self.names),
            nvmlDeviceGetHandleByIndex=lambda i: i,
            nvmlDeviceGetName=self.names.__getitem__,
            nvmlDeviceGetUtilizationRates=lambda i: SimpleNamespace(gpu=12),
            nvmlDeviceGetMemoryInfo=self.memory,
            nvmlDeviceGetComputeRunningProcesses=self.processes,
        ))
        self.enterContext(patch.object(
            pynvml, "nvmlDeviceGetMemoryInfo_v2", self.memory, create=True
        ))

    def memory(self, i):
        self.assertNotEqual(i, 1)
        return SimpleNamespace(total=100, used=20, free=80)

    def processes(self, i):
        self.assertNotEqual(i, 1)
        return [SimpleNamespace(pid=123, usedGpuMemory=20 + i)]

    def test_npu_is_skipped_without_renumbering_gpus(self):
        info = device_utils.get_nvidia_gpu_info()
        self.assertEqual(list(info), ["gpu-0", "gpu-2"])
        self.assertEqual(info["gpu-2"]["name"], "GPU B")
        self.assertEqual(device_utils.get_per_process_gpu_memory(strict=True),
                         {123: {0: 20, 2: 22}})

    def test_cuda_visibility_is_preserved(self):
        os.environ["CUDA_VISIBLE_DEVICES"] = "2,0"
        info = device_utils.get_nvidia_gpu_info()
        self.assertEqual(info["gpu-0"]["name"], "GPU B")
        self.assertEqual(info["gpu-1"]["name"], "GPU A")

    def test_real_gpu_failure_is_still_reported(self):
        with patch.object(pynvml, "nvmlDeviceGetComputeRunningProcesses",
                          side_effect=pynvml.NVMLError_NotSupported()):
            with self.assertRaises(pynvml.NVMLError_NotSupported):
                device_utils.get_per_process_gpu_memory(strict=True)


if __name__ == "__main__":
    unittest.main()
