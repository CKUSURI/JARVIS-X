"""Isolated, read-only HUD view of a manually selected test PNG."""
import struct
from time import monotonic

from PySide6.QtCore import QObject, Property, QProcess, QThread, Signal, Slot

import image_probe


class OcrJob(QThread):
    def __init__(self, parent, name, language):
        super().__init__(parent)
        self.name = name
        self.language = language
        self.result = {"status": "unavailable"}

    def run(self):
        try:
            command = image_probe.ocr_command(self.language)
            raster = image_probe.read_png(self.name)
        except (OSError, ValueError, struct.error):
            self.result = {"status": "invalid_input"}
            return
        if self.isInterruptionRequested():
            return

        # Own Tesseract directly. No shell, assistant worker or temporary image.
        process = QProcess()
        process.setStandardErrorFile(QProcess.nullDevice())
        deadline = monotonic() + image_probe.TIMEOUT
        process.start(command[0], command[1:])
        try:
            if not process.waitForStarted(1500):
                return
            process.write(raster)
            process.closeWriteChannel()
            while process.state() != QProcess.NotRunning:
                if self.isInterruptionRequested():
                    return
                if monotonic() >= deadline:
                    self.result = {"status": "timeout"}
                    return
                process.waitForFinished(50)
            if process.exitStatus() == QProcess.NormalExit and process.exitCode() == 0:
                self.result = image_probe.ocr_result(bytes(process.readAllStandardOutput()))
        finally:
            if process.state() != QProcess.NotRunning:
                process.kill()
                process.waitForFinished(-1)


class OcrPanel(QObject):
    changed = Signal()

    def __init__(self, parent):
        super().__init__(parent)
        self.job = None
        self.message = ""
        self.output = ""
        self.cancelled = False

    @Property(bool, notify=changed)
    def busy(self):
        return self.job is not None

    @Property(str, notify=changed)
    def status(self):
        return self.message

    @Property(str, notify=changed)
    def text(self):
        return self.output

    @Slot(str, str)
    def start(self, name, language):
        if self.busy:
            return
        self.cancelled = False
        self.output = ""
        self.message = "Распознавание…"
        self.job = OcrJob(self, name, language)
        self.job.finished.connect(self.finish)
        self.job.start()
        self.changed.emit()

    @Slot()
    def clear(self):
        if self.job:
            self.cancelled = True
            self.job.requestInterruption()
        self.message = ""
        self.output = ""
        self.changed.emit()

    @Slot()
    def finish(self):
        job = self.job
        self.job = None
        if not self.cancelled:
            result = job.result
            self.message = {
                "invalid_input": "Проверьте имя, формат и размер PNG.",
                "unavailable": "Проверьте Tesseract и выбранный языковой пакет.",
                "timeout": "Время распознавания истекло.",
                "empty": "Текст не найден.",
                "ok": "Показаны первые 4096 символов." if result.get("truncated") else "Готово.",
            }[result["status"]]
            self.output = result.get("untrusted_text", "")
        job.deleteLater()
        self.changed.emit()

    def shutdown(self):
        self.clear()
        if self.job:
            self.job.wait()
