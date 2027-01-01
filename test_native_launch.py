import os
from pathlib import Path
import subprocess
import unittest
from unittest.mock import Mock, patch

from assistant import respond
import native_launch as native


class NativeLaunchTests(unittest.TestCase):
    def test_recognized_commands_skip_blocked_script(self):
        def run(argv, **kwargs):
            if argv[0].lower().endswith("powershell.exe"):
                return Mock(returncode=1, stderr=b"PSSecurityException UnauthorizedAccess")
            self.assertEqual(argv[1:3], ["-I", "-S"])
            self.assertEqual(Path(argv[3]), Path(native.__file__).absolute())
            self.assertEqual(len(argv), 5)
            self.assertEqual(kwargs["timeout"], 10)
            return Mock(returncode=20 + native.RESULTS.index("started"))

        with patch.object(subprocess, "run", side_effect=run) as execute:
            for alias, key in (("блокнот", "notepad"), ("калькулятор", "calculator")):
                result = respond("Открой " + alias, voice_control=True)
                self.assertEqual(result["status"], "started")
                self.assertIn("не подтверждено", result["answer"])
                self.assertEqual(execute.call_args.args[0][-1], key)
            self.assertEqual(execute.call_count, 2)
            self.assertEqual(respond("Найди приложение Steam")["status"], "unavailable")

    def test_timeout_and_unknown_exit_do_not_retry(self):
        for outcome, expected in ((subprocess.TimeoutExpired("helper", 10), "timeout"),
                                  (Mock(returncode=0), "unavailable")):
            with patch.object(subprocess, "run", side_effect=[outcome]) as run:
                self.assertEqual(respond("Открой блокнот", voice_control=True)["status"], expected)
                self.assertEqual(run.call_count, 1)

    def test_no_arbitrary_targets(self):
        with patch.object(subprocess, "run") as run:
            self.assertEqual(native.request("notepad.exe"), "blocked")
            self.assertEqual(respond("Запусти powershell", voice_control=True)["status"], "blocked")
            run.assert_not_called()

    def test_fixed_executable_and_visible_window(self):
        root = Path("synthetic-system")
        with patch.object(native, "system_directory", return_value=root), \
                patch.object(native, "visible", side_effect=[True, False, True]), \
                patch.object(subprocess, "Popen") as start:
            self.assertEqual(native.launch("calculator"), "already_running")
            start.assert_not_called()
            self.assertEqual(native.launch("notepad"), "ok")
            self.assertEqual(start.call_args.args[0], [str(root / "notepad.exe")])
            self.assertFalse(start.call_args.kwargs["shell"])

    def test_no_window_or_refused(self):
        with patch.object(native, "system_directory", return_value=Path("system")), \
                patch.object(native, "visible", return_value=False), \
                patch.object(native.time, "monotonic", side_effect=[10, 18]), \
                patch.object(subprocess, "Popen", side_effect=[Mock(), PermissionError, FileNotFoundError]):
            self.assertEqual(native.launch("notepad"), "started")
            self.assertEqual(native.launch("notepad"), "denied")
            self.assertEqual(native.launch("calculator"), "missing")

    @unittest.skipUnless(os.name == "nt", "Windows callback ABI")
    def test_synthetic_window_requires_identity_and_uncloaked_state(self):
        api = Mock()
        api.user32.EnumWindows.side_effect = lambda visit, data: visit(123, data) or 1
        api.kernel32.OpenProcess.return_value = 456
        api.kernel32.GetPackageFamilyName.return_value = 1
        path = Path("system/notepad.exe")

        def query(process, flags, buffer, size):
            buffer.value = str(path)
            return 1

        api.kernel32.QueryFullProcessImageNameW.side_effect = query
        api.dwmapi.DwmGetWindowAttribute.side_effect = [1, 0]
        with patch.object(native.c, "windll", api):
            self.assertFalse(native.visible(Path("other/notepad.exe"), "family"))
            self.assertFalse(native.visible(path, "family"))
            self.assertTrue(native.visible(path, "family"))
        self.assertEqual(api.kernel32.CloseHandle.call_count, 3)

    @unittest.skipUnless(os.name == "nt", "Windows API")
    def test_system_directory_does_not_depend_on_environment(self):
        with patch.dict(os.environ, {"SystemRoot": "untrusted"}):
            self.assertTrue(native.system_directory().is_absolute())
