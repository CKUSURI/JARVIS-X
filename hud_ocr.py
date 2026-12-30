"""Isolated, read-only HUD view of one explicit image."""
import struct
from time import monotonic

from PySide6.QtCore import QObject, Property, QProcess, QThread, QTimer, Signal, Slot

import image_probe
from window_ocr import Frame, Target, WindowSource


class OcrJob(QThread):
    def __init__(self, parent, name, language, raster=None):
        super().__init__(parent)
        self.name = name
        self.raster = raster
        self.language = language
        self.result = {"status": "unavailable"}

    def run(self):
        try:
            if self.language is None:
                from omni_regions import prepare_png

                width, height, gray = prepare_png(self.name, allow_analysis=True)
                self.result = {"status": "prepared", "size": (
                    f"PNG {width}×{height} → {gray.width()}×{gray.height()} пикс. "
                    "Детектор OmniParser не подключён.")}
                return
            command = image_probe.ocr_command(self.language)
            raster = image_probe.read_png(self.name) if self.raster is None else self.raster
            self.raster = None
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

    def __init__(self, parent, source: WindowSource | None = None):
        super().__init__(parent)
        self.source = source
        self.target = None
        self.pending = None
        self.request = None
        self.timer = QTimer(self, interval=25)
        self.timer.timeout.connect(self.poll_window)
        self.job = None
        self.message = ""
        self.output = ""
        self.cancelled = False

    @Property(bool, notify=changed)
    def busy(self):
        return self.job is not None or self.pending is not None

    @Property(bool, notify=changed)
    def windowAvailable(self):
        return self.source is not None

    @Property(str, notify=changed)
    def windowLabel(self):
        return self.target.label() if self.target else ""

    def check_request(self, request):
        if request is not self.request or monotonic() >= self.deadline:
            raise TimeoutError

    @Slot()
    def pickWindow(self):
        if self.busy or self.source is None:
            return
        self.clear()
        if self.source is None:
            return
        self.pending = "pick"
        self.deadline = monotonic() + 30
        try:
            self.request = request = object()
            self.check_request(request)
            self.source.pick(request)
            self.check_request(request)
        except Exception:
            self.refuse()
            return
        self.message = "Выберите одно окно."
        self.timer.start()
        self.changed.emit()

    @Slot(str)
    def readWindow(self, language):
        if self.busy or self.target is None or language not in ("eng", "rus"):
            return
        if monotonic() >= self.deadline:
            self.refuse()
            return
        self.pending = "capture"
        self.language = language
        self.deadline = min(self.deadline, monotonic() + 3)
        self.request = request = object()
        try:
            self.check_request(request)
            if self.source.current(self.target) != self.target:
                raise ValueError
            self.check_request(request)
            self.source.capture_once(self.target, request)
            self.check_request(request)
        except Exception:
            self.refuse()
            return
        self.message = "Получение одного кадра…"
        self.timer.start()
        self.changed.emit()

    def refuse(self):
        self.clear()
        self.message = "Окно недоступно, изменилось или истекло время. Выберите заново."
        self.changed.emit()

    def poll_window(self):
        if not self.pending:
            if self.target and monotonic() >= self.deadline:
                self.refuse()
            return
        try:
            request = self.request
            self.check_request(request)
            reply = self.source.poll()
            self.check_request(request)
            if reply is None:
                return
            token, result = reply
            if token is not request:
                raise ValueError
            self.timer.stop()
            if self.pending == "pick":
                if not isinstance(result, Target):
                    raise ValueError
                result.label()
                self.target = result
                self.deadline = monotonic() + 30
                self.pending = self.request = None
                self.timer.start()
                self.message = "Проверьте окно перед разовым захватом."
                self.changed.emit()
                return
            if not isinstance(result, Frame) or self.source.current(self.target) != self.target:
                raise ValueError
            self.check_request(request)
            raster = result.raster(self.target)
            self.check_request(request)
            self.pending = self.target = None
            if not self.release_source():
                raise ValueError
            self.check_request(request)
        except Exception:
            self.refuse()
            return
        self.pending = self.target = self.request = None
        self.launch(None, self.language, raster)

    @Property(str, notify=changed)
    def status(self):
        return self.message

    @Property(str, notify=changed)
    def text(self):
        return self.output

    @Slot(str)
    def checkPng(self, name):
        if name and not self.busy:
            self.clear()
            self.launch(name, None)

    @Slot(str, str)
    def start(self, name, language):
        if self.busy:
            return
        self.clear()
        self.launch(name, language)

    def launch(self, name, language, raster=None):
        self.cancelled = False
        self.output = ""
        self.message = "Проверка PNG…" if language is None else "Распознавание…"
        self.job = OcrJob(self, name, language, raster)
        self.job.finished.connect(self.finish)
        self.job.start()
        self.changed.emit()

    def release_source(self):
        source, self.source = self.source, None
        try:
            if source.cancel() is True:
                self.source = source
                return True
        except Exception:
            pass
        return False

    @Slot()
    def clear(self):
        self.timer.stop()
        self.request = None
        if self.pending or self.target:
            self.pending = self.target = None
            if self.source is not None:
                self.release_source()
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
                "prepared": result.get("size", ""),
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
        self.source = None
        if self.job:
            self.job.wait()
