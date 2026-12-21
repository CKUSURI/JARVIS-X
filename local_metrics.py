"""Local Windows and NVIDIA metrics shared by the HUD and assistant."""
import csv
import ctypes
from ctypes import wintypes
import math
import os
import shutil
import subprocess
import time


class MemoryStatus(ctypes.Structure):
    _fields_ = [("length", wintypes.DWORD), ("load", wintypes.DWORD)] + [
        (name, ctypes.c_uint64) for name in (
            "total", "available", "page_total", "page_available", "virtual_total",
            "virtual_available", "extended_available",
        )
    ]


def cpu_times():
    times = [ctypes.c_uint64() for _ in range(3)]
    if not ctypes.windll.kernel32.GetSystemTimes(*(ctypes.byref(value) for value in times)):
        return None
    return tuple(value.value for value in times)


def cpu_load(previous, current):
    if previous is None or current is None:
        return None
    idle, kernel, user = (end - start for start, end in zip(previous, current))
    total = kernel + user
    return 100 * (total - idle) / total if total > 0 and 0 <= idle <= total else None


def local_sample(previous):
    current = cpu_times()
    memory = MemoryStatus(length=ctypes.sizeof(MemoryStatus))
    has_memory = ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(memory))
    gib = 1024 ** 3
    try:
        disk = shutil.disk_usage(os.environ.get("SystemDrive", "C:") + "\\")
    except OSError:
        disk = None
    return current, {
        "cpu": cpu_load(previous, current), "cpu_temp": None,
        "ram": 100 * (memory.total - memory.available) / memory.total if has_memory and memory.total else None,
        "ram_used": (memory.total - memory.available) / gib if has_memory else None,
        "ram_available": memory.available / gib if has_memory else None,
        "disk_free": disk.free / gib if disk else None, "disk_busy": None,
    }


GPU_FIELDS = ("gpu", "gpu_temp", "vram_used", "vram_total")
GPU_QUERY = ("--query-gpu=name,utilization.gpu,temperature.gpu,memory.used,memory.total",
             "--format=csv,noheader,nounits")


def parse_nvidia(output):
    rows = [row for row in csv.reader(output.splitlines(), skipinitialspace=True) if len(row) == 5]
    chosen = next((row for row in rows if "RTX 4060" in row[0]), rows[0] if rows else None)
    if chosen is None:
        return {}
    values = {}
    for key, value in zip(GPU_FIELDS, chosen[1:]):
        try:
            number = float(value)
        except ValueError:
            continue
        if math.isfinite(number) and number >= 0:
            values[key] = number
    if "gpu" in values and values["gpu"] > 100:
        del values["gpu"]
    return {"gpu_name": chosen[0], **values}


def status_summary():
    previous = cpu_times()
    time.sleep(0.2)
    _, values = local_sample(previous)
    nvidia = shutil.which("nvidia-smi")
    if nvidia:
        try:
            probe = subprocess.run([nvidia, *GPU_QUERY], capture_output=True, timeout=1.5,
                                   creationflags=subprocess.CREATE_NO_WINDOW)
            if probe.returncode == 0:
                values.update(parse_nvidia(probe.stdout.decode("utf-8", errors="replace")))
        except (OSError, subprocess.SubprocessError):
            pass
    lines = []
    if values.get("cpu") is not None:
        lines.append(f"Загрузка процессора {values['cpu']:.0f} процентов.")
    if values.get("ram_available") is not None:
        lines.append(f"Доступно {values['ram_available']:.1f} гигабайта оперативной памяти.")
    if values.get("disk_free") is not None:
        lines.append(f"На системном диске свободно {values['disk_free']:.1f} гигабайта.")
    if values.get("gpu") is not None:
        lines.append(f"Загрузка видеокарты {values['gpu']:.0f} процентов.")
    if values.get("gpu_temp") is not None:
        lines.append(f"Температура видеокарты {values['gpu_temp']:.0f} градусов.")
    return " ".join(lines)
