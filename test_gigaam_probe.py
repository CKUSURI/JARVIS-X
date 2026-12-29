import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch

import gigaam_probe
import voice_runtime as voice


class GigaAMTests(unittest.TestCase):
    def test_truncated_wav_never_reaches_either_engine(self):
        with patch.object(subprocess, "run", return_value=Mock(returncode=0, stdout=b'"partial"')) as run:
            with self.assertRaises(ValueError):
                voice.transcribe(voice.silent_wav()[:-100], gigaam="model")
            run.assert_not_called()

    def test_local_model_contract(self):
        engine = Mock()
        build = engine.OfflineRecognizer.from_transducer
        stream = build.return_value.create_stream.return_value
        stream.result.text = " Ответ "
        with tempfile.TemporaryDirectory() as tmp, patch.dict("sys.modules", sherpa_onnx=engine):
            root = Path(tmp).resolve()
            with self.assertRaises(ValueError):
                gigaam_probe.recognize(voice.silent_wav(), root)
            for name in ("encoder.int8.onnx", "decoder.onnx", "joiner.onnx", "tokens.txt"):
                (root / name).touch()
            with self.assertRaises(ValueError):
                gigaam_probe.recognize(voice.silent_wav(31), root)
            with self.assertRaises(ValueError):
                gigaam_probe.recognize(voice.silent_wav()[:-100], root)
            build.assert_not_called()
            self.assertEqual(gigaam_probe.recognize(voice.silent_wav(), root), "Ответ")
            self.assertEqual(build.call_args.kwargs["feature_dim"], 64)
            self.assertEqual(stream.accept_waveform.call_args.args[0], 16000)
            build.return_value.decode_stream.assert_called_once_with(stream)

    def test_wav_cli_never_routes_transcript(self):
        with tempfile.TemporaryDirectory() as tmp:
            wav = Path(tmp) / "sample.wav"
            wav.write_bytes(voice.silent_wav())
            argv = ["voice_runtime.py", "--wav", str(wav), "--stt-only", "--gigaam", tmp]
            with patch.object(voice.sys, "argv", argv), patch.object(voice, "respond") as respond, \
                    patch.object(voice, "emit") as emit, patch.object(subprocess, "run") as run:
                run.return_value = Mock(returncode=0, stdout=json.dumps("Открой документы").encode())
                self.assertEqual(voice.main(), 0)
                self.assertEqual(emit.call_args.kwargs["question"], "Открой документы")
                self.assertEqual(run.call_count, 1)
                self.assertIn("gigaam_probe.py", run.call_args.args[0][2])
                respond.assert_not_called()

    def test_wav_cli_retries_cpu_after_missing_gigaam_and_invalid_gpu_reply(self):
        settings = {"JARVIS_WHISPER_PYTHON": "python", "JARVIS_WHISPER_MODEL": "cpu-model",
                    "JARVIS_WHISPER_GPU_MODEL": "gpu-model"}
        with tempfile.TemporaryDirectory() as tmp:
            wav = Path(tmp) / "test.wav"
            data = voice.silent_wav()
            wav.write_bytes(data)
            argv = ["voice_runtime.py", "--wav", str(wav), "--stt-only", "--gigaam", tmp]
            for invalid in (b'null', b'{"text":null}', b'[]'):
                replies = [Mock(returncode=1), Mock(returncode=0, stdout=invalid),
                           Mock(returncode=0, stdout=b'{"text":"ok"}')]
                with self.subTest(invalid=invalid), patch.dict(voice.os.environ, settings), \
                        patch.object(voice.sys, "argv", argv), patch.object(voice, "emit") as emit, \
                        patch.object(subprocess, "run", side_effect=replies) as run:
                    self.assertEqual(voice.main(), 0)
                    self.assertEqual(emit.call_args.kwargs["question"], "ok")
                    self.assertEqual(run.call_args.args[0][-1], "cpu")
                    self.assertEqual(run.call_args.kwargs["input"], data)

    def test_whisper_fallback(self):
        env = {"JARVIS_WHISPER_MODEL": "local", "JARVIS_WHISPER_PYTHON": "python"}
        for failure in (subprocess.TimeoutExpired("probe", 15), Mock(returncode=1),
                        Mock(returncode=0, stdout=b'""'), Mock(returncode=0, stdout=b"invalid")):
            with patch.dict(voice.os.environ, env, clear=True), patch.object(voice, "emit"), \
                    patch.object(subprocess, "run", side_effect=[failure, Mock(returncode=0, stdout=b'{"text":"ok"}')]) as run:
                self.assertEqual(voice.transcribe(voice.silent_wav(), gigaam="model"), "ok")
                self.assertIn("whisper_probe.py", run.call_args.args[0][4])

    def test_rejects_microphone_and_command_mode(self):
        for source in (["--microphone", "--stt-only"], ["--wav", "fixture.wav"]):
            with patch.object(voice.sys, "argv", ["voice_runtime.py", "--gigaam", "model", *source]), \
                    patch("sys.stderr"), patch.object(voice, "capture") as capture:
                with self.assertRaises(SystemExit):
                    voice.main()
                capture.assert_not_called()
