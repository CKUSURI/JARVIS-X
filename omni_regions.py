"""Experimental OmniParser v3 region proposals for one explicitly provided PNG."""
import math

from PySide6.QtCore import Qt
from PySide6.QtGui import QImage

from image_probe import read_png


def prepare_png(name, *, allow_analysis=False):
    """Validate and resize one permitted PNG without loading the detector."""
    if allow_analysis is not True:
        raise PermissionError
    image = QImage.fromData(read_png(name), "PGM")
    if image.isNull():
        raise ValueError
    width, height = image.width(), image.height()
    scale = 1280 / max(width, height)
    w, h = max(1, round(width * scale)), max(1, round(height * scale))
    small = image.scaled(w, h, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
    gray = small.convertToFormat(QImage.Format_Grayscale8)
    if gray.isNull():
        raise ValueError
    return width, height, gray


def proposals(name, local_infer, *, allow_analysis=False):
    """Trusted host supplies a CPU inference callable. No screen or input APIs."""
    width, height, gray = prepare_png(name, allow_analysis=allow_analysis)
    import numpy as np

    scale = 1280 / max(width, height)
    w, h = gray.width(), gray.height()
    pixels = np.frombuffer(gray.constBits(), np.uint8).reshape(h, gray.bytesPerLine())
    canvas = np.full((1, 3, 1280, 1280), 114, dtype=np.float32)
    canvas[:, :, :h, :w] = pixels[:, :w]
    outputs = local_infer(canvas / 255)
    if len(outputs) != 6:
        raise ValueError
    regions = []
    for i, stride in enumerate((8, 16, 32)):
        grid = 1280 // stride
        logits, distances = outputs[2*i:2*i+2]
        for array, channels in ((logits, 1), (distances, 4)):
            if (not isinstance(array, np.ndarray) or array.shape != (1, channels, grid, grid)
                    or array.dtype != np.float32 or not np.isfinite(array).all()):
                raise ValueError
        # A positive logit corresponds to probability > 0.5.
        for y, x in np.argwhere(logits[0, 0] > 0):
            left, top, right, bottom = distances[0, :, y, x].tolist()
            if min(left, top, right, bottom) < 0:
                raise ValueError
            unit = stride / scale
            x1 = max(0, math.floor((x + .5 - left) * unit))
            y1 = max(0, math.floor((y + .5 - top) * unit))
            x2 = min(width, math.ceil((x + .5 + right) * unit))
            y2 = min(height, math.ceil((y + .5 + bottom) * unit))
            if x1 < x2 and y1 < y2:
                regions.append((float(logits[0, 0, y, x]), (x1, y1, x2, y2)))
    return [box for _, box in sorted(regions, reverse=True)[:64]]
