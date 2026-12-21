from io import StringIO
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock, Mock, patch

import voice_runtime


class VoiceRuntimeTests(unittest.TestCase):
    def test_explicit_audio_selection_rejects_reassigned_index_before_capture(self):
        sound = Mock()
        sound.query_devices.return_value = {"name": "Новое устройство"}
        argv = ["voice_runtime.py", "--microphone", "--play", "--local", "--input-device", "3",
                "--input-name", "Выбранный микрофон"]
        with patch.object(voice_runtime.sys, "argv", argv), patch.dict(
            voice_runtime.sys.modules, {"sounddevice": sound},
        ), patch.object(voice_runtime, "capture") as capture, patch.object(voice_runtime, "emit"):
            self.assertEqual(voice_runtime.main(), 1)
        sound.query_devices.assert_called_once_with(3, "input")
        capture.assert_not_called()

    def test_synthesis_failure_keeps_verified_command_and_skips_playback(self):
        argv = ["voice_runtime.py", "--microphone", "--local", "--play", "--omit-transcript"]
        with patch.object(voice_runtime.sys, "argv", argv), patch.object(
            voice_runtime, "capture", return_value=b"pcm",
        ), patch.object(voice_runtime, "transcribe", return_value="Открой документы"), patch(
            "folder_tools.open_folder", return_value=("ok", "Папка открыта."),
        ) as command, patch.object(voice_runtime, "synthesize", return_value=b"invalid"), patch.object(
            voice_runtime, "playback",
        ) as playback, patch.object(voice_runtime, "emit") as emit, patch.object(voice_runtime, "record_voice_route") as journal:
            self.assertEqual(voice_runtime.main(), voice_runtime.SPEECH_UNAVAILABLE_EXIT)
        command.assert_called_once_with("documents")
        playback.assert_not_called()
        self.assertIn("answer", [call.args[0] for call in emit.call_args_list])
        self.assertEqual(emit.call_args.args[0], "speech_unavailable")
        self.assertEqual(journal.call_args.args[1]["status"], "ok")
        self.assertTrue(all(call.args[0] == "[текст скрыт]" for call in journal.call_args_list))
        self.assertEqual(journal.call_args.kwargs["playback"], "failed")

    def test_voice_stop_bypasses_model_and_playback(self):
        argv = ["voice_runtime.py", "--microphone", "--local", "--play"]
        with patch.object(voice_runtime.sys, "argv", argv), patch.object(
            voice_runtime, "capture", return_value=b"pcm",
        ), patch.object(voice_runtime, "transcribe", return_value="Джарвис, выключи микрофон!"), patch(
            "assistant.ollama_reply",
        ) as model, patch.object(voice_runtime, "synthesize") as synth, patch.object(
            voice_runtime, "emit",
        ) as emit, patch.object(voice_runtime, "record_voice_route") as journal:
            self.assertEqual(voice_runtime.main(), 0)
        model.assert_not_called()
        synth.assert_not_called()
        self.assertEqual(emit.call_args.args[0], "voice_stopped")
        self.assertEqual(journal.call_args.args[1]["action"], "stop_voice_session")

    def test_legacy_context_cannot_populate_cloud_history(self):
        legacy = [{"role": "user", "content": "Локальная реплика"},
                  {"role": "assistant", "content": "Локальный ответ"}]
        with patch.object(voice_runtime.sys, "stdin", StringIO(json.dumps(legacy))):
            self.assertEqual(voice_runtime.context_from_stdin(), (legacy, [], ""))
        with patch.object(voice_runtime.sys, "stdin", StringIO('{"local":[],"cloud":[{}]}')):
            with self.assertRaises(ValueError):
                voice_runtime.context_from_stdin()

    def test_microphone_dialogue_routes_folder_command_and_records_verified_outcome(self):
        argv = ["voice_runtime.py", "--microphone", "--local", "--play"]
        speech = voice_runtime.silent_wav()
        for phrase in ("Джарвис, открой папку с фотографиями", "Открой папку с фотографиями",
                       "Жарвис открой папу с фотографиями", "Джервис, открой папку с фотографиями",
                       "Джерес, открой папку с фотографиями", "Для рви с открой папку с фотографиями",
                       "Джарбис, открой папку с фотографиями"):
            with self.subTest(phrase=phrase), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                journal = root / "state" / "voice-routing.jsonl"

                def verify_checkpoint(*_):
                    route = json.loads(journal.read_text(encoding="utf-8"))["route"]
                    self.assertEqual((route["result"], route["playback"]), ("ok", "pending"))
                    return speech

                with patch.object(voice_runtime, "ROOT", root), patch.object(voice_runtime.sys, "argv", argv):
                    with patch.object(voice_runtime, "capture", return_value=b"secret audio"), patch.object(
                        voice_runtime, "transcribe", return_value=phrase,
                    ), patch("folder_tools.open_folder", return_value=("ok", "Подтверждённая папка")) as tool:
                        with patch("assistant.ollama_reply") as ollama, patch.object(
                            voice_runtime, "synthesize", side_effect=verify_checkpoint,
                        ) as synthesize, patch.object(voice_runtime, "emit"), patch.object(
                            voice_runtime, "playback", return_value=("G733", False),
                        ) as playback:
                            self.assertEqual(voice_runtime.main(), 0)
                tool.assert_called_once_with("pictures")
                ollama.assert_not_called()
                synthesize.assert_called_once_with("Подтверждённая папка", 1.0)
                self.assertIsNone(playback.call_args.args[-1])
                raw = journal.read_text(encoding="utf-8")
                checkpoint, route = [json.loads(line)["route"] for line in raw.splitlines()]
                self.assertEqual(route.pop("turn_id"), checkpoint["turn_id"])
                self.assertGreaterEqual(route.pop("capture_to_playback_ms"), 0)
                self.assertEqual(route, {
                    "recognized": phrase, "tool": "open_folder", "result": "ok",
                    "provider": "windows", "reason": "local_tool", "fallback_reason": None,
                    "output_device": "G733", "playback": "done",
                })
                self.assertNotIn("secret audio", raw)
    def test_whisper_prefers_cuda_when_configured(self):
        settings = {"JARVIS_WHISPER_PYTHON": "python", "JARVIS_WHISPER_MODEL": "small",
                    "JARVIS_WHISPER_GPU_MODEL": "medium"}
        with patch.dict(voice_runtime.os.environ, settings), patch.object(voice_runtime, "emit"):
            result = Mock(returncode=0, stdout=b'{"text":"ok"}')
            with patch.object(voice_runtime.subprocess, "run", return_value=result) as run:
                self.assertEqual(voice_runtime.transcribe(b"wav", already_gated=True, jarvis_hint=True), "ok")
        self.assertEqual(run.call_args.args[0][-5:], ["medium", "--device", "cuda", "--jarvis-hint", "--already-gated"])
        self.assertEqual(run.call_args.kwargs["input"], b"wav")

    def test_whisper_retries_same_audio_on_cpu_after_gpu_failure(self):
        settings = {"JARVIS_WHISPER_PYTHON": "python", "JARVIS_WHISPER_MODEL": "small",
                    "JARVIS_WHISPER_GPU_MODEL": "medium"}
        started = voice_runtime.subprocess.TimeoutExpired("cuda", 15)
        for failed in (started, Mock(returncode=1)):
            with self.subTest(failed=failed):
                result = Mock(returncode=0, stdout=b'{"text":"ok"}')
                with patch.dict(voice_runtime.os.environ, settings), patch.object(voice_runtime, "emit") as emit:
                    with patch.object(voice_runtime.subprocess, "run", side_effect=[failed, result]) as run:
                        self.assertEqual(voice_runtime.transcribe(b"wav"), "ok")
                self.assertEqual(run.call_args.args[0][-3:], ["small", "--device", "cpu"])
                self.assertEqual([attempt.kwargs["input"] for attempt in run.call_args_list], [b"wav", b"wav"])
                emit.assert_called_once_with("stt_backend", device="cpu", model="small", fallback=True)

    def test_recognition_only_skips_model_and_synthesis(self):
        argv = ["voice_runtime.py", "--microphone", "--stt-only", "--local"]
        with patch.object(voice_runtime.sys, "argv", argv):
            with patch.object(voice_runtime, "capture", return_value=b"wav"):
                with patch.object(voice_runtime, "transcribe", return_value="Контроль"):
                    with patch.object(voice_runtime, "respond") as model, patch.object(voice_runtime, "synthesize") as tts:
                        with patch.object(voice_runtime, "emit") as emit:
                            self.assertEqual(voice_runtime.main(), 0)
        self.assertEqual(emit.call_args.args[0], "recognized")
        model.assert_not_called()
        tts.assert_not_called()

    def test_capture_emits_rms_and_peak_for_pcm16(self):
        sound = Mock()
        with patch.dict(voice_runtime.sys.modules, {"sounddevice": sound}):
            with patch.object(voice_runtime, "read_pcm", return_value=(b"\x00\x20" * 800, 8000, 8192, "G733")):
                with patch.object(voice_runtime, "emit") as emit:
                    voice_runtime.capture(1)
        metrics = emit.call_args.kwargs
        self.assertEqual(emit.call_args.args[0], "capture_metrics")
        self.assertEqual((metrics["rms"], metrics["peak"]), (8192.0, 8192))
        self.assertEqual((metrics["rms_dbfs"], metrics["peak_dbfs"]), (-12.04, -12.04))

    def test_microphone_reports_levels_without_writing_audio(self):
        sound = Mock()
        sound.query_devices.return_value = {"name": "G733 fixture", "default_samplerate": 16000}
        stream = MagicMock()
        stream.__enter__.return_value.samplerate = 16000
        stream.__enter__.return_value.read.return_value = (b"\x00\x20" * 1600, False)
        sound.RawInputStream.return_value = stream
        peaks = []
        pcm, rate, peak, name = voice_runtime.read_pcm(sound, 1, 1, peaks.append)
        self.assertEqual((rate, peak, name), (16000, 8192, "G733 fixture"))
        self.assertEqual(len(pcm), 32000)
        self.assertEqual(peaks, [8192] * 10)

    def test_selects_g733_on_wasapi(self):
        sound = Mock()
        sound.query_hostapis.return_value = [{"name": "MME"}, {"name": "Windows WASAPI"}]
        sound.query_devices.return_value = [
            {"name": "G733", "max_input_channels": 1, "hostapi": 0},
            {"name": "G733", "max_input_channels": 1, "hostapi": 1},
        ]
        self.assertEqual(voice_runtime.device_index(sound, "input"), 1)

    def test_missing_headset_uses_default_and_absent_microphone_is_handled(self):
        sound = Mock()
        sound.query_hostapis.return_value = []
        sound.query_devices.return_value = []
        sound.default.device = (-1, 4)
        self.assertEqual(voice_runtime.device_index(sound, "output"), 4)
        with patch.dict(voice_runtime.sys.modules, {"sounddevice": sound}):
            with patch.object(voice_runtime.sys, "argv", ["voice_runtime.py", "--microphone"]):
                with patch.object(voice_runtime, "emit") as emit:
                    self.assertEqual(voice_runtime.main(), 1)
                    self.assertIn("Микрофон недоступен", emit.call_args.kwargs["message"])
        sound.RawInputStream.assert_not_called()

    def test_failed_local_connection_is_reported_without_playback(self):
        with patch.object(voice_runtime.sys, "argv", ["voice_runtime.py", "--microphone", "--play", "--local"]):
            with patch.object(voice_runtime, "capture", return_value=b"wav"):
                with patch.object(voice_runtime, "transcribe", return_value="Вопрос"):
                    with patch.object(voice_runtime, "respond", side_effect=voice_runtime.LocalModelUnavailable("test")):
                        with patch.object(voice_runtime, "play") as play:
                            with patch.object(voice_runtime, "emit") as emit, patch.object(voice_runtime, "record_voice_route"):
                                self.assertEqual(voice_runtime.main(), voice_runtime.MODEL_UNAVAILABLE_EXIT)
                                self.assertEqual(emit.call_args.args[0], "model_unavailable")
        play.assert_not_called()

    def test_silence_ends_before_model_or_playback(self):
        with patch.object(voice_runtime.sys, "argv", ["voice_runtime.py", "--microphone", "--play", "--local"]):
            with patch.object(voice_runtime, "capture", side_effect=voice_runtime.NoSpeech("тишина")):
                with patch.object(voice_runtime, "respond") as respond, patch.object(voice_runtime, "play") as play:
                    with patch.object(voice_runtime, "emit") as emit:
                        self.assertEqual(voice_runtime.main(), 2)
                        self.assertEqual(emit.call_args.args[0], "no_speech")
        respond.assert_not_called()
        play.assert_not_called()
