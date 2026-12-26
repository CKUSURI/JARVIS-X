"""Standalone metadata check. Run beside the locally built helper."""
from pathlib import Path
import subprocess
import sys


def check(executable, args):
    if len(args) != 3 or any(not (1 <= len(s) <= 20 and s.isascii() and s.isdecimal())
                             for s in args):
        return 2
    try:
        result = subprocess.run([str(executable), *args], timeout=3, stdin=subprocess.DEVNULL,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired):
        return 3
    return result.returncode if result.returncode in (0, 2) else 3


if __name__ == "__main__":
    sys.exit(check(Path(__file__).resolve().with_name("wgc_metadata.exe"), sys.argv[1:]))
