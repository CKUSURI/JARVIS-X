"""Read one explicitly named local test PNG. OCR output is untrusted data."""
import argparse
import json
import os
from pathlib import Path, PureWindowsPath
import re
import stat
import struct
import subprocess
import zlib

from PySide6.QtGui import QImage, QPainter


INBOX = Path(__file__).resolve().parent / "test-state-vision"
ENGINE = (Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Tesseract-OCR" / "tesseract.exe"
          if os.name == "nt" else Path("/usr/bin/tesseract"))
MAX_BYTES = 4 * 1024 * 1024
MAX_PIXELS = 4_194_304
TIMEOUT = 8


def inbox_identity():
    info = INBOX.lstat()
    if (not stat.S_ISDIR(info.st_mode) or INBOX.is_junction()
            or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
        raise ValueError
    return info


def read_png(name):
    if not re.fullmatch(r"[\w][\w .-]{0,95}\.png", name, re.IGNORECASE) or PureWindowsPath(name).is_reserved():
        raise ValueError
    path = INBOX / name
    folder = inbox_identity()
    info = path.lstat()
    if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > MAX_BYTES
            or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
        raise ValueError
    # A matching file descriptor alone cannot detect a substituted parent.
    if not os.path.samestat(folder, inbox_identity()):
        raise ValueError
    with path.open("rb") as source:
        opened = os.fstat(source.fileno())
        if (not os.path.samestat(info, opened) or not os.path.samestat(opened, path.lstat())
                or not os.path.samestat(folder, inbox_identity())):
            raise ValueError
        data = source.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES or not data.startswith(b"\x89PNG\r\n\x1a\n\0\0\0\rIHDR"):
        raise ValueError
    width, height = struct.unpack(">II", data[16:24])
    if not (0 < width <= 4096 and 0 < height <= 4096 and width * height <= MAX_PIXELS):
        raise ValueError

    # Keep only the static raster. Do not inflate text, profiles or animation frames.
    png = bytearray(data[:8])
    pos = 8
    while pos + 12 <= len(data):
        end = pos + 12 + int.from_bytes(data[pos:pos + 4], "big")
        kind = data[pos + 4:pos + 8]
        if end > len(data) or kind == b"acTL":
            raise ValueError
        if zlib.crc32(data[pos + 4:end - 4]) != int.from_bytes(data[end - 4:end], "big"):
            raise ValueError
        if kind in (b"IHDR", b"PLTE", b"IDAT", b"tRNS", b"IEND"):
            png.extend(data[pos:end])
        if kind == b"IEND":
            if end != len(data) or end - pos != 12:
                raise ValueError
            break
        pos = end
    else:
        raise ValueError
    image = QImage.fromData(bytes(png), "PNG")
    if image.isNull() or (image.width(), image.height()) != (width, height):
        raise ValueError
    # Flatten transparency on white so hidden RGB values cannot become OCR text.
    canvas = QImage(width, height, QImage.Format_RGB32)
    canvas.fill(0xffffffff)
    painter = QPainter(canvas)
    painter.drawImage(0, 0, image)
    painter.end()
    gray = canvas.convertToFormat(QImage.Format_Grayscale8)
    stride = gray.bytesPerLine()
    pixels = gray.constBits()
    rows = b"".join(pixels[y * stride:y * stride + width] for y in range(height))
    return f"P5\n{width} {height}\n255\n".encode("ascii") + rows


def ocr_command(language):
    if language not in ("eng", "rus"):
        raise ValueError
    return [str(ENGINE), "stdin", "stdout", "-l", language, "--psm", "6"]


def ocr_result(output):
    text = output.decode("utf-8", errors="replace").strip()
    return {"status": "ok" if text else "empty", "untrusted_text": text[:4096], "truncated": len(text) > 4096}


def inspect_image(name, language="eng"):
    if language not in ("eng", "rus"):
        return {"status": "invalid_input"}
    try:
        raster = read_png(name)
    except (OSError, ValueError, struct.error):
        return {"status": "invalid_input"}
    try:
        result = subprocess.run(
            ocr_command(language),
            input=raster, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=TIMEOUT,
        )
    except subprocess.TimeoutExpired:
        return {"status": "timeout"}
    except OSError:
        return {"status": "unavailable"}
    if result.returncode:
        return {"status": "unavailable"}
    return ocr_result(result.stdout)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("name", help="PNG filename inside test-state-vision")
    parser.add_argument("--lang", choices=("eng", "rus"), default="eng")
    args = parser.parse_args()
    result = inspect_image(args.name, args.lang)
    print(json.dumps(result, ensure_ascii=True))
    return 0 if result["status"] in ("ok", "empty") else 1


if __name__ == "__main__":
    raise SystemExit(main())
