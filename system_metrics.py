"""Local Windows and NVIDIA samples for the HUD."""
import ctypes
from ctypes import wintypes
import os
import shutil

from PySide6.QtCore import QObject, Property, QProcess, QTimer, Signal, Slot

from local_metrics import GPU_FIELDS, GPU_QUERY, cpu_load, local_sample, parse_nvidia


class CounterValue(ctypes.Structure):
    _fields_ = [("status", wintypes.DWORD), ("value", ctypes.c_double)]


class DiskActivity:
    def __init__(self):
        self.api = ctypes.windll.pdh
        self.query = ctypes.c_void_p()
        self.counter = ctypes.c_void_p()
        drive = os.environ.get("SystemDrive", "C:")
        if self.api.PdhOpenQueryW(None, None, ctypes.byref(self.query)) == 0:
            path = f"\\LogicalDisk({drive})\\% Idle Time"
            if self.api.PdhAddEnglishCounterW(self.query, path, None, ctypes.byref(self.counter)) != 0:
                self.close()

    def sample(self):
        if not self.query or self.api.PdhCollectQueryData(self.query) != 0:
            return None
        result = CounterValue()
        status = self.api.PdhGetFormattedCounterValue(self.counter, 0x200, None, ctypes.byref(result))
        if status == 0 and result.status in (0, 1) and 0 <= result.value <= 100:
            return 100 - result.value
        return None

    def close(self):
        if self.query:
            self.api.PdhCloseQuery(self.query)
        self.query = ctypes.c_void_p()


class SystemMetrics(QObject):
    changed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.values = {}
        self.history = {key: [] for key in ("cpu", "gpu", "ram", "vram")}
        self.previous = None
        self.enabled = False
        self.disk = None
        self.nvidia = shutil.which("nvidia-smi")
        self.timer = QTimer(self, interval=2000)
        self.timer.timeout.connect(self.sample)
        self.timeout = QTimer(self, interval=1500, singleShot=True)
        self.process = QProcess(self)
        self.timeout.timeout.connect(self.process.kill)
        self.process.finished.connect(self.gpu_finished)
        self.process.errorOccurred.connect(self.gpu_error)

    @Property("QVariantMap", notify=changed)
    def snapshot(self):
        return {**self.values, **{key + "_history": list(values) for key, values in self.history.items()}}

    @Slot(int)
    def setInterval(self, milliseconds):
        self.timer.setInterval(max(1000, min(milliseconds, 10000)))

    @Slot(bool)
    def setEnabled(self, enabled):
        if self.enabled == enabled:
            return
        self.enabled = enabled
        self.previous = None
        if enabled:
            self.disk = DiskActivity()
            self.timer.start()
            self.sample()
        else:
            self.timer.stop()
            self.disk.close()
            self.disk = None
            self.timeout.stop()
            if self.process.state() != QProcess.NotRunning:
                self.process.kill()

    def append(self, key, value):
        self.history[key] = (self.history[key] + [value])[-30:]

    def sample(self):
        self.previous, local = local_sample(self.previous)
        local["disk_busy"] = self.disk.sample()
        self.values.update(local)
        for key in ("cpu", "ram"):
            self.append(key, local[key])
        self.changed.emit()
        if self.nvidia and self.process.state() == QProcess.NotRunning:
            self.process.start(self.nvidia, list(GPU_QUERY))
            self.timeout.start()
        elif not self.nvidia:
            self.update_gpu({})

    def gpu_finished(self, code, status):
        self.timeout.stop()
        output = bytes(self.process.readAllStandardOutput()).decode("utf-8", errors="replace")
        self.process.readAllStandardError()
        if self.enabled and self.nvidia:
            self.update_gpu(parse_nvidia(output) if code == 0 and status == QProcess.NormalExit else {})

    def gpu_error(self, error):
        if error == QProcess.FailedToStart and self.enabled:
            self.timeout.stop()
            self.update_gpu({})

    def update_gpu(self, values):
        for key in (*GPU_FIELDS, "gpu_name"):
            self.values[key] = values.get(key)
        self.append("gpu", values.get("gpu"))
        total = values.get("vram_total")
        used = values.get("vram_used")
        self.append("vram", 100 * used / total if total and used is not None else None)
        self.changed.emit()

    @Slot()
    def shutdown(self):
        self.setEnabled(False)
        if self.process.state() != QProcess.NotRunning:
            self.process.waitForFinished(300)
