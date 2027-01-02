import unittest
from unittest.mock import patch
from telemetry import Telemetry


class MonitorTests(unittest.TestCase):
    def test_slow_poll_gets_latest_sixty_including_missing_and_zero(self):
        monitor = Telemetry('.')
        with patch.object(monitor, 'read_gpus') as read:
            for i in range(65):
                read.return_value = [] if i == 10 else [dict(total_bytes=100, used_bytes=i,
                    free_bytes=100-i, utilization=0, power_w=1), {}]
                monitor.collect()
                if i == 30:
                    snapshot = monitor.recent
        self.assertEqual(len(snapshot), 31)
        self.assertEqual(len(monitor.recent), 60)
        self.assertEqual(monitor.recent[0]['used'], 5)
        self.assertIsNone(monitor.recent[5]['utilization'])
        self.assertEqual(monitor.recent[-1]['utilization'], 0)
        self.assertEqual(monitor.recent[-1]['ts'], monitor.sample['ts'])

    def test_driver_failure_falls_back_without_repeated_init(self):
        monitor = Telemetry('.')
        with patch('telemetry.NvmlReader', side_effect=OSError) as init, patch(
                'telemetry.run', return_value='0, GPU, 80, 50, 30, 0, 55, 12.3, 400') as run:
            for _ in range(2):
                self.assertEqual(monitor.read_gpus()[0]['power_w'], 12.3)
            init.assert_called_once()
            self.assertEqual(run.call_count, 2)
