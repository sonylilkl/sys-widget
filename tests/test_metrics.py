"""No external executables, registry edits or real network access."""

import unittest
from unittest.mock import patch

from sys_widget import metrics
from sys_widget.startup import autostart_command


class MetricTests(unittest.TestCase):
    def test_first_sample_queries_gpu_once(self):
        collector = metrics.Collector()
        with (
            patch.object(metrics, "query_gpu", return_value={"percent": 40}) as gpu,
            patch.object(metrics, "pick_network", return_value={"recv": 1, "sent": 1}),
            patch.object(collector.stop_event, "wait", return_value=False),
            patch.object(collector.stop_event, "is_set", side_effect=[False, True]),
        ):
            collector._run()
        gpu.assert_called_once()
        self.assertEqual(collector.snapshot()["gpu"]["percent"], 40)

    def test_missing_gpu_does_not_reuse_stale_reading(self):
        collector = metrics.Collector()
        with (
            patch.object(metrics, "query_gpu", side_effect=[{"percent": 40}, None]) as gpu,
            patch.object(metrics, "pick_network", return_value={"recv": 1, "sent": 1}),
        ):
            for _ in range(4):
                collector._sample()
            self.assertEqual(collector.snapshot()["gpu"]["percent"], 40)
            collector._sample()
            self.assertIsNone(collector.snapshot()["gpu"])
            self.assertEqual(gpu.call_count, 2)

    def test_failed_gpu_command_discards_output(self):
        failed = metrics.subprocess.CompletedProcess(["nvidia-smi"], 1, "24, 321, 4096, 55")
        with (
            patch.object(metrics, "_gpu_exe", return_value="nvidia-smi"),
            patch.object(metrics.subprocess, "run", return_value=failed),
        ):
            self.assertIsNone(metrics.query_gpu())

    def test_counter_reset(self):
        collector = metrics.Collector()
        with (
            patch.object(metrics, "query_gpu", return_value=None),
            patch.object(
                metrics, "pick_network", side_effect=[{"recv": 10, "sent": 5}, {"recv": 3, "sent": 2}]
            ),
        ):
            collector._sample()
            collector._sample()
        self.assertEqual(collector.snapshot()["net"], {"down_bps": 0, "up_bps": 0})

    def test_packaged_startup(self):
        with patch("sys.frozen", True, create=True):
            self.assertNotIn(".py", autostart_command())
