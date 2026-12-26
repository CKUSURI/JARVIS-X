"""Contract for a trusted, nonblocking, single-window adapter. No OS capture here."""
from dataclasses import dataclass
from typing import Protocol
import unicodedata

import image_probe


@dataclass(frozen=True)
class Target:
    hwnd: int
    pid: int
    process_start: int
    title: str
    # Session-bound capability. A handle or title alone cannot identify a window.
    token: str

    def label(self):
        if (any(type(n) is not int or n <= 0 for n in (self.hwnd, self.pid, self.process_start))
                or not self.token or not self.title.strip() or len(self.title) > 256
                or any(unicodedata.category(c)[0] in "CZ" and c != " " for c in self.title)):
            raise ValueError
        return f"PID {self.pid} · HWND {self.hwnd:#x}\n{self.title}"


@dataclass(frozen=True)
class Frame:
    target: Target
    width: int
    height: int
    gray: bytes

    def raster(self, expected):
        if (self.target != expected or type(self.gray) is not bytes
                or any(type(n) is not int or not 1 <= n <= 4096 for n in (self.width, self.height))
                or len(self.gray) != self.width * self.height
                or len(self.gray) > min(image_probe.MAX_BYTES, image_probe.MAX_PIXELS)):
            raise ValueError
        return f"P5\n{self.width} {self.height}\n255\n".encode("ascii") + self.gray


class WindowSource(Protocol):
    """All methods return immediately. No frame acquisition during selection.

    Refuse protected, unsupported, hidden or non-isolated targets. Only the
    selected window is permitted. cancel must discard outstanding results.
    """

    def pick(self) -> None: ...
    def current(self, target: Target) -> Target | None: ...
    def capture_once(self, target: Target) -> None: ...
    def poll(self) -> Target | Frame | None: ...  # None while pending, raise on refusal
    def cancel(self) -> None: ...
