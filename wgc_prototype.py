"""Test-only WGC lifecycle. No native bindings, desktop enumeration or HUD registration."""
from contextlib import ExitStack
from dataclasses import dataclass
from functools import wraps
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


def cancel_on_error(method):
    @wraps(method)
    def guarded(self, *args, **kwargs):
        try:
            return method(self, *args, **kwargs)
        except Exception:
            self.cancel()
            raise
    return guarded


def release(callback, *args):
    # WinRT close and event removal are void. Reject unexpected status values.
    if callback(*args) is not None:
        raise RuntimeError


def dimensions(size):
    shape = size.width, size.height
    if (any(type(n) is not int or not 1 <= n <= 4096 for n in shape)
            or shape[0] * shape[1] > min(image_probe.MAX_BYTES, image_probe.MAX_PIXELS)):
        raise ValueError
    return shape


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
        self.shape = None
        self.delivered = False

    def check_time(self):
        if self.disabled or monotonic() >= self.deadline:
            raise TimeoutError

    def check(self):
        self.check_time()
        if self.target is not None:
            state = self.bridge.inspect(self.target.hwnd)
            if (not isinstance(state, WindowState) or state.identity != self.target
                    or state.visible is not True or state.minimized is not False
                    or state.protected is not False or state.isolated is not True or self.closed.is_set()):
                raise PermissionError
            self.check_time()
            if self.shape is not None and dimensions(self.item.size) != self.shape:
                raise ValueError
            if self.closed.is_set():
                raise PermissionError
            self.check_time()

    @cancel_on_error
    def pick(self, request):
        if self.disabled or self.request is not None or self.target is not None or request is None:
            raise PermissionError
        self.request = request
        self.deadline = monotonic() + 30
        if self.bridge.is_supported() is not True:
            raise PermissionError
        self.check_time()
        self.bridge.pick(request)
        self.check_time()

    @cancel_on_error
    def current(self, target):
        if target is None or target != self.target or self.item is None:
            self.cancel()
            return None
        self.check()
        return self.target

    @cancel_on_error
    def capture_once(self, target, request):
        if self.request is None:
            raise PermissionError
        self.deadline = min(self.deadline, monotonic() + 3)
        if (request is None or request is self.request or self.pool is not None or self.delivered
                or target is None or self.current(target) != target):
            raise PermissionError
        self.request = request
        size = self.item.size
        self.shape = dimensions(size)
        self.check()
        self.pool = self.bridge.create_free_threaded(self.device, self.bgra8, 1, size, request=request)
        self.capture.callback(release, self.pool.close)
        self.check()
        session = self.pool.create_capture_session(self.item)
        self.capture.callback(release, session.close)
        self.check()
        session.start_capture()
        self.check()

    def check_frame(self, frame):
        if frame.request is not self.request or dimensions(frame.content_size) != self.shape:
            raise ValueError
        self.check()

    @cancel_on_error
    def poll(self):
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
            self.check()
            # A late Closed notification can only invalidate its original selection.
            signal = self.closed
            cookie = self.item.add_closed(lambda *_: signal.set())
            self.resources.callback(release, self.item.remove_closed, cookie)
            self.check()
            self.deadline = monotonic() + 30
            return token, target
        if self.pool is None:
            return None
        frame = self.pool.try_get_next_frame()
        if frame is None:
            self.check()
            return None
        self.capture.callback(release, frame.close)
        self.check()
        self.check_frame(frame)
        surface = frame.surface
        self.check()
        data = self.bridge.packed_bgra(surface, *self.shape)
        self.check()
        self.check_frame(frame)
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
        self.shape = None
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
