"""One explicit title hint on a trusted host-owned asyncio loop."""
import asyncio
from time import monotonic

from PySide6.QtCore import QObject, Property, QTimer, Signal, Slot

from mcp_window import window_hint


class WindowHints(QObject):
    changed = Signal()

    def __init__(self, parent, host=None):
        super().__init__(parent)
        self.host = host
        self.timed_out = False
        self.pending = None
        self.message = ""
        self.timer = QTimer(self, interval=50)
        self.timer.timeout.connect(self.poll)

    @Property(bool, notify=changed)
    def ready(self):
        return self.host is not None and self.host[0].is_running() and self.pending is None

    @Property(str, notify=changed)
    def status(self):
        if self.timed_out:
            return "Время ожидания истекло. Windows-MCP отключён."
        if not self.host or not self.host[0].is_running():
            return "Windows-MCP недоступен."
        return self.message or "Проверка не запускалась."

    @Slot(str)
    def check(self, alias):
        if not self.ready or alias not in ("блокнот", "калькулятор"):
            return
        loop, session = self.host
        task = window_hint(session, alias, allow_title_scan=True)
        try:
            self.pending = asyncio.run_coroutine_threadsafe(task, loop)
        except RuntimeError:
            task.close()
            self.shutdown()
            return
        self.deadline = monotonic() + 3
        self.label = alias.capitalize()
        self.message = "Проверка заголовков…"
        self.timer.start()
        self.changed.emit()

    def poll(self):
        if self.pending is None:
            return
        if not self.pending.done():
            if monotonic() >= self.deadline:
                self.timed_out = True
                self.shutdown()
            return
        self.timer.stop()
        future, self.pending = self.pending, None
        try:
            matched = future.result() == "possible_match"
        except Exception:
            matched = False
        self.message = self.label + (" — возможно совпадение заголовка." if matched
                                     else " — результат неопределён.")
        self.changed.emit()

    @Slot()
    def reset(self):
        self.timer.stop()
        if self.pending is not None:
            self.pending.cancel()
            self.pending = None
        self.message = ""
        self.changed.emit()

    def shutdown(self):
        self.host = None
        self.reset()
