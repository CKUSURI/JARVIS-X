import unittest
from unittest.mock import patch

try:
    from system_metrics import SystemMetrics, cpu_load, parse_nvidia
except ModuleNotFoundError as error:
    if error.name != "PySide6":
        raise
    SystemMetrics = None


@unittest.skipIf(SystemMetrics is None, "PySide6 unavailable")
class MetricsTests(unittest.TestCase):
    def test_cpu_uses_deltas_and_excludes_idle(self):
        self.assertEqual(cpu_load((10, 20, 10), (30, 50, 20)), 50)
        self.assertIsNone(cpu_load(None, (30, 50, 20)))
        self.assertIsNone(cpu_load((30, 50, 20), (10, 20, 10)))

    def test_nvidia_selects_4060_and_tolerates_missing_sensors(self):
        data = parse_nvidia("Other adapter, 24, 40, 100, 4000\nRTX 4060, 35, N/A, 1234, 8188")
        self.assertEqual(data, {"gpu_name": "RTX 4060", "gpu": 35, "vram_used": 1234, "vram_total": 8188})
        self.assertEqual(parse_nvidia("NVIDIA-SMI failed"), {})

    def test_missing_nvidia_clears_previous_values_and_bounds_history(self):
        with patch("system_metrics.shutil.which", return_value=None):
            model = SystemMetrics()
        model.update_gpu({"gpu": 90, "gpu_temp": 52, "vram_used": 300, "vram_total": 1000})
        for _ in range(35):
            model.update_gpu({})
        self.assertIsNone(model.snapshot["gpu"])
        self.assertIsNone(model.snapshot["gpu_temp"])
        self.assertEqual(model.snapshot["vram_history"], [None] * 30)
