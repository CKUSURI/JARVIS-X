"""Test-only WGC lifecycle. No native bindings, desktop enumeration or HUD registration."""
from contextlib import ExitStack
from dataclasses import dataclass
from threading import Event
from time import monotonic
from typing import Protocol

from PySide6.QtGui import QImage

import image_probe
from window_ocr import Frame, Target, WindowSource


@dataclass(frozen=True)
class WindowState:
    identity: Target
    visible: bool
    minimized: bool
    protected: bool
    isolated: bool


class Bridge(Protocol):
    """Nonblocking test boundary. Never pass blocking COM objects to the HUD.

    A future isolated worker must own the picker, WGC and D3D device. Only
    return a user-selected top-level HWND, never a monitor or desktop. Bind
    the selection token at pick time. Reject unknown protection or identity.
    """
    def pick(self, request: object) -> None: ...
    def selection(self) -> tuple[object, Target] | None: ...
    def inspect(self, hwnd: int) -> WindowState | None: ...
    def is_supported(self) -> bool: ...
    def create_for_window(self, hwnd: int): ...
    def create_free_threaded(self, device, pixel_format, count, size, *, request: object): ...
    def packed_bgra(self, surface, width: int, height: int) -> bytes: ...
    def cancel(self) -> bool: ...


def grayscale(data, width, height):
    # The bridge must strip D3D row padding before handing over bounded bytes.
    if type(data) is not bytes or len(data) != 4 * width * height:
        raise ValueError
    if data[3::4].count(255) != width * height:
        raise PermissionError
    image = QImage(data, width, height, width * 4, QImage.Format_ARGB32)
    gray = image.convertToFormat(QImage.Format_Grayscale8)
    if gray.isNull():
        raise ValueError
    stride = gray.bytesPerLine()
    bits = gray.constBits()
    return b"".join(bits[y * stride:y * stride + width] for y in range(height))


class WgcPrototype(WindowSource):
    """One item per pick, one new pool per confirmed capture. Polled by OcrPanel."""

    def __init__(self, bridge: Bridge, device, bgra8):
        self.bridge = bridge
        self.device = device
        self.bgra8 = bgra8
        self.disabled = False
        self.request = self.target = self.item = self.pool = None
        self.resources = ExitStack()
        self.capture = ExitStack()
        self.delivered = False

    def check(self):
        if self.disabled or monotonic() >= self.deadline:
            raise TimeoutError
        if self.target is not None:
            state = self.bridge.inspect(self.target.hwnd)
            if (not isinstance(state, WindowState) or state.identity != self.target
                    or state.visible is not True or state.minimized is not False
                    or state.protected is not False or state.isolated is not True or self.closed.is_set()):
                raise PermissionError
            if monotonic() >= self.deadline:
                raise TimeoutError

    def pick(self, request):
        if self.disabled or self.request is not None or self.target is not None or request is None:
            raise PermissionError
        self.request = request
        self.deadline = monotonic() + 30
        if self.bridge.is_supported() is not True:
            raise PermissionError
        self.bridge.pick(request)

    def current(self, target):
        if target is None or target != self.target or self.item is None:
            return None
        self.check()
        return self.target

    def capture_once(self, target, request):
        if (request is None or request is self.request or self.pool is not None or self.delivered
                or target is None or self.current(target) != target):
            raise PermissionError
        self.request = request
        self.deadline = min(self.deadline, monotonic() + 3)
        try:
            size = self.item.size
            self.shape = size.width, size.height
            if (any(type(n) is not int or not 1 <= n <= 4096 for n in self.shape)
                    or size.width * size.height > min(image_probe.MAX_BYTES, image_probe.MAX_PIXELS)):
                raise ValueError
            self.check()
            self.pool = self.bridge.create_free_threaded(self.device, self.bgra8, 1, size, request=request)
            self.capture.callback(self.pool.close)
            session = self.pool.create_capture_session(self.item)
            self.capture.callback(session.close)
            self.check()
            session.start_capture()
            self.check()
        except Exception:
            self.cancel()
            raise

    def poll(self):
        try:
            return self._poll()
        except Exception:
            self.cancel()
            raise

    def _poll(self):
        if self.request is None or self.delivered:
            return None
        self.check()
        if self.target is None:
            selected = self.bridge.selection()
            self.check()
            if selected is None:
                return None
            token, target = selected
            if token is not self.request or type(target) is not Target:
                raise PermissionError
            target.label()
            self.target = target
            self.closed = Event()
            self.check()
            self.item = self.bridge.create_for_window(target.hwnd)
            # A late Closed notification can only invalidate its original selection.
            signal = self.closed
            cookie = self.item.add_closed(lambda *_: signal.set())
            self.resources.callback(self.item.remove_closed, cookie)
            self.check()
            self.deadline = monotonic() + 30
            return token, target
        if self.pool is None:
            return None
        frame = self.pool.try_get_next_frame()
        if frame is None:
            self.check()
            return None
        self.capture.callback(frame.close)
        self.check()
        size = frame.content_size
        if frame.request is not self.request or (size.width, size.height) != self.shape:
            raise ValueError
        data = self.bridge.packed_bgra(frame.surface, *self.shape)
        try:
            self.capture.close()
        except Exception:
            self.disabled = True
            raise
        self.pool = None
        self.delivered = True
        self.check()
        pixels = grayscale(data, *self.shape)
        self.check()
        return self.request, Frame(self.target, *self.shape, pixels)

    def cancel(self):
        if self.request is None:
            return not self.disabled
        self.request = self.target = self.item = self.pool = None
        self.delivered = False
        for cleanup in (self.capture.close, self.resources.close):
            try:
                cleanup()
            except Exception:
                self.disabled = True
        try:
            if self.bridge.cancel() is not True:
                self.disabled = True
        except Exception:
            self.disabled = True
        return not self.disabled
