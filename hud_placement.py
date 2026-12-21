"""Screen geometry independent of Qt and the windowing backend."""


def intersection(window, screen):
    x, y, width, height = window
    sx, sy, sw, sh = screen
    return max(0, min(x + width, sx + sw) - max(x, sx)) * max(0, min(y + height, sy + sh) - max(y, sy))


def place(saved, size, screens, primary):
    """Keep a visible position, otherwise clamp or center on the primary screen."""
    width, height = size
    target = primary
    if saved is not None:
        candidate = (*saved, width, height)
        areas = [(intersection(candidate, screen), screen) for screen in screens]
        if areas:
            overlap, screen = max(areas, key=lambda item: item[0])
            if overlap:
                target = screen
            else:
                saved = None
    x, y, sw, sh = target
    width, height = min(width, sw), min(height, sh)
    if saved is None:
        return x + (sw - width) // 2, y + (sh - height) // 2, width, height
    return min(max(saved[0], x), x + sw - width), min(max(saved[1], y), y + sh - height), width, height
