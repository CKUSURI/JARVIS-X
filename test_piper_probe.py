"""Run the actual stdin/stdout probe against isolated, synthetic Piper packages."""
from io import BytesIO
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
import wave


class PiperTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.script = root / "piper_probe.py"
        shutil.copyfile(Path(__file__).with_name(self.script.name), self.script)
        self.home = root / "state" / "piper"
        self.home.mkdir(parents=True)
        self.model = "ru_RU-denis-medium.onnx"
        (self.home / self.model).touch()
        (self.home / (self.model + ".json")).write_text("{}")

    def package(self, name):
        package = self.home / "site" / name
        data = package / "espeak-ng-data"
        data.mkdir(parents=True)
        (data / "phondata").touch()
        (package / "config.py").write_text("from types import SimpleNamespace as SynthesisConfig")
        (package / "__init__.py").write_text("""
from pathlib import Path
import os
class PiperVoice:
    @classmethod
    def load(cls, model, config_path, espeak_data_dir):
        assert Path(model).name == os.environ.get("EXPECTED_MODEL", "ru_RU-denis-medium.onnx")
        assert Path(config_path).name == os.environ.get("EXPECTED_JSON", "ru_RU-denis-medium.onnx.json")
        assert Path(espeak_data_dir).parent.name == os.environ.get("EXPECTED_PARENT", __name__)
        return cls()
    def synthesize_wav(self, text, target, syn_config):
        assert text == 'test' and syn_config.length_scale == 0.8
        assert syn_config.noise_scale == syn_config.noise_w_scale == 0
        target.setparams((1, 2, 22050, 0, 'NONE', ''))
        target.writeframes(bytes(20))
""")

    def probe(self, **options):
        env = {k: v for k, v in os.environ.items() if not k.startswith(("JARVIS_PIPER_", "EXPECTED_"))}
        return subprocess.run([sys.executable, "-I", "-S", "-B", str(self.script), "1.25", "--deterministic"],
                              input=b"test", capture_output=True, env={**env, **options}, timeout=8)

    def test_new_package_and_legacy(self):
        self.package("piper")
        for name in ("piper", "piper_tts"):
            if name == "piper_tts":
                self.package(name)
            result = self.probe(EXPECTED_PARENT=name)
            self.assertEqual(result.returncode, 0, result.stderr)
            with wave.open(BytesIO(result.stdout)) as wav:
                self.assertEqual((wav.getframerate(), wav.getnframes()), (22050, 10))

    def test_explicit_paths_and_invalid_overrides(self):
        self.package("piper_tts")
        (self.home / "new.onnx").touch()
        (self.home / "custom.json").write_text("{}")
        (self.home / "data").mkdir()
        (self.home / "data" / "phondata").touch()
        result = self.probe(JARVIS_PIPER_MODEL="new.onnx", JARVIS_PIPER_CONFIG="custom.json",
                            JARVIS_PIPER_ESPEAK="data", EXPECTED_MODEL="new.onnx",
                            EXPECTED_JSON="custom.json", EXPECTED_PARENT="piper")
        self.assertEqual(result.returncode, 0, result.stderr)
        for value in ("missing.onnx", "../other.onnx", "//host/share/a.onnx", "https://host/a.onnx"):
            result = self.probe(JARVIS_PIPER_MODEL=value)
            self.assertNotEqual(result.returncode, 0)
            self.assertFalse(result.stdout)

    def test_linked_root_and_linked_espeak_rejected(self):
        self.package("piper_tts")
        for directory in (self.home, self.home / "site" / "piper_tts" / "espeak-ng-data"):
            with self.subTest(directory=directory.name):
                moved = directory.rename(directory.with_name(directory.name + "-outside"))
                try:
                    directory.symlink_to(moved, target_is_directory=True)
                except OSError:
                    moved.rename(directory)
                    self.skipTest("Directory symlinks unavailable")
                try:
                    result = self.probe()
                    self.assertNotEqual(result.returncode, 0)
                    self.assertFalse(result.stdout)
                finally:
                    directory.unlink()
                    moved.rename(directory)
