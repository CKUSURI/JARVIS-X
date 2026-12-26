import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch
import wave

import numpy as np

import qwen_local as q
import voice_runtime as runtime


class LocalVoice(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.ref = self.root / "ref.wav"
        with wave.open(str(self.ref), "wb") as f:
            f.setparams((1, 2, 24000, 0, "NONE", ""))
            f.writeframes(bytes(144000))
        self.model = self.root / "model"
        for folder, names in q.FILES.items():
            directory = self.model / folder
            directory.mkdir()
            for name in names:
                (directory / name).write_bytes(b"{}")
        self.token = self.model / "speech_tokenizer" / "config.json"
        self.token.write_text('{"model_type":"qwen3_tts_tokenizer_12hz"}')
        transcript = self.root / "ref.txt"
        transcript.write_text("Тест", encoding="utf-8")
        (self.model / "config.json").write_text(json.dumps(dict(
            model_type="qwen3_tts", tts_model_type="base", tts_model_size="0b6")))
        self.enterContext(patch.dict(os.environ, JARVIS_QWEN_MODEL=str(self.model),
            JARVIS_QWEN_REFERENCE=str(self.ref), JARVIS_QWEN_TRANSCRIPT=str(transcript),
            JARVIS_QWEN_PYTHON=str(Path(sys.executable).resolve())))
        self.api = Mock()
        self.enterContext(patch.dict(sys.modules, qwen_tts=self.api))
        self.load = self.api.Qwen3TTSModel.from_pretrained
        self.generate = self.load.return_value.generate_voice_clone
        self.generate.return_value = ([np.array([0., .5, -.5])], 24000)

    def test_turn(self):
        dest = self.root / "out.wav"
        args = ["voice_runtime.py", "--local", "--wav", str(self.ref), "--output", str(dest)]

        def worker(command, **kw):
            self.assertEqual(kw["env"]["HF_HUB_OFFLINE"], "1")
            self.assertEqual(kw["timeout"], 120)
            self.assertNotIn("Привет", command)
            return Mock(returncode=0, stdout=q.render(kw["input"].decode()))

        with patch.object(runtime, "transcribe", return_value="вопрос"), patch.object(
            runtime, "respond", return_value={"answer": "Привет", "source": "local"}
        ), patch.object(runtime, "emit"), patch.object(
            runtime, "synthesize", return_value=self.ref.read_bytes()
        ) as piper, patch.object(subprocess, "run", side_effect=worker) as run:
            with patch.object(sys, "argv", args):
                self.assertEqual(runtime.main(), 0)
            run.assert_not_called()
            with patch.object(sys, "argv", args + ["--qwen-local"]):
                self.assertEqual(runtime.main(), 0)
            piper.assert_called_once()
            self.assertEqual(len(q.pcm(dest.read_bytes(), 45)), 6)
            self.load.assert_called_once_with(str(self.model), local_files_only=True,
                                              trust_remote_code=False, use_safetensors=True)
            self.assertEqual(self.generate.call_args.kwargs["ref_text"], "Тест")
            self.assertIsInstance(self.generate.call_args.kwargs["ref_audio"][0], np.ndarray)

    def test_refusal(self):
        for path in ("https://example.invalid", "//server/share", "relative", ""):
            with patch.dict(os.environ, JARVIS_QWEN_REFERENCE=path):
                self.assertRaises(ValueError, q.render, "x")
        self.ref.write_bytes(b"invalid")
        self.assertRaises(ValueError, q.render, "x")
        self.ref.write_bytes(bytes(600001))
        self.assertRaises(ValueError, q.render, "x")
        self.load.assert_not_called()
        self.assertRaises(PermissionError, q.offline, "socket.connect", ())

    def test_invalid_output(self):
        for data in ([], [np.nan], [np.inf], np.zeros(q.MAX_OUTPUT + 1)):
            self.generate.return_value = ([data], 24000)
            self.assertRaises(ValueError, q.render, "x")

    def test_timeout_or_missing_model(self):
        with patch.object(subprocess, "run", side_effect=subprocess.TimeoutExpired("test", 120)):
            self.assertRaisesRegex(ValueError, "время", q.synthesize, "x")
        with patch.dict(os.environ, JARVIS_QWEN_MODEL=""):
            self.assertRaisesRegex(ValueError, "локальную", q.synthesize, "x")

    def test_missing_tokenizer(self):
        self.token.unlink()
        self.assertRaises(ValueError, q.render, "x")
        self.load.assert_not_called()

    def test_odd_pcm(self):
        data = bytearray(self.ref.read_bytes())
        data[40:44] = (143999).to_bytes(4, "little")
        self.assertRaises(ValueError, q.pcm, bytes(data), 12)

    def test_nested_redirect(self):
        original = Path.lstat
        def redirected(path):
            if path == self.token:
                return Mock(st_file_attributes=1024)
            return original(path)
        with patch.object(Path, "lstat", redirected):
            self.assertRaises(ValueError, q.render, "x")
        if os.name != "nt":
            self.token.unlink()
            self.token.symlink_to(self.ref)
            self.assertRaises(ValueError, q.render, "x")
        self.load.assert_not_called()

    def test_unexpected_adapter(self):
        (self.model / "adapter_config.json").write_text("{}")
        self.assertRaises(ValueError, q.render, "x")
        self.load.assert_not_called()
