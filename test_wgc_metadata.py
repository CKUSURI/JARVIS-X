import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from native.probe import check


class MetadataTests(unittest.TestCase):
    def test_timeout_and_invalid_input(self):
        with patch("subprocess.run", side_effect=subprocess.TimeoutExpired("probe", 3)) as run:
            self.assertEqual(check("probe", ["-1", "2", "3"]), 2)
            run.assert_not_called()
            self.assertEqual(check("probe", ["1", "2", "3"]), 3)
            self.assertEqual(run.call_args.kwargs["timeout"], 3)

    @unittest.skipUnless(sys.platform == "win32" and os.getenv("GITHUB_ACTIONS") == "true",
                         "Requires MSVC and Windows SDK on Windows CI")
    def test_sdk_negative_inputs(self):
        root = Path(__file__).resolve().parent
        with tempfile.TemporaryDirectory() as out:
            subprocess.run(["cmd.exe", "/d", "/c", "native\\build.cmd"],
                           cwd=root, check=True, timeout=120,
                           env={**os.environ, "WGC_BUILD_DIR": out})
            exe = Path(out) / "wgc_metadata.exe"
            for args in (["0", "1", "1"], ["1", "4294967296", "1"],
                         ["1", "1", "18446744073709551616"]):
                self.assertEqual(check(exe, args), 2)
            # Invalid HWND and synthetic creation time, only our own test PID.
            result = subprocess.run([str(exe), "18446744073709551615", str(os.getpid()), "1"],
                                    timeout=3, capture_output=True)
            self.assertEqual((result.returncode, result.stdout, result.stderr), (3, b"", b""))
