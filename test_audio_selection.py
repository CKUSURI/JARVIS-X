"""Synthetic PortAudio snapshots only. Never open a real audio endpoint."""
from contextlib import redirect_stdout
from io import StringIO
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, Mock, patch

from PySide6.QtGui import QGuiApplication

import audio_diagnostics
import hud
import voice_runtime


class InputTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ["QT_QPA_PLATFORM"] = "offscreen"
        cls.app = QGuiApplication.instance() or QGuiApplication(["input-test"])

    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.model = hud.Dashboard(root / "queue.db", local_text=True)
        self.addCleanup(self.model.shutdown)
        self.sd = Mock()
        self.enterContext(patch.dict(sys.modules, {"sounddevice": self.sd}))
        self.enterContext(patch.object(audio_diagnostics, "microphone_permissions", return_value={}))
        self.enterContext(patch.object(self.model.voice, "start"))
        self.scan("G733")
        self.model.selectInput(1)

    def scan(self, *names):
        devices = [dict(name=name, hostapi=0, max_input_channels=1, max_output_channels=1,
                        default_samplerate=48000) for name in names]
        self.sd.query_devices.side_effect = lambda i=None, kind=None: devices if i is None else devices[i]
        self.sd.query_hostapis.return_value = [{"name": "Windows WASAPI"}]
        with patch.object(sys, "argv", ["audio_diagnostics.py", "devices"]), redirect_stdout(StringIO()) as out:
            self.assertEqual(audio_diagnostics.main(), 0)
        self.model.apply_devices(json.loads(out.getvalue()))

    def test_unplug_reconnect_requires_choice(self):
        self.model.toggleMicrophone()
        self.model.resume_timer.start(750)
        self.scan()
        self.assertFalse(self.model.listeningSession)
        self.assertFalse(self.model.resume_timer.isActive())
        self.scan("Other", "G733")
        self.model.voice.start.reset_mock()
        for action in (self.model.toggleMicrophone, self.model.speakOnce,
                       self.model.testRecognition, self.model.testMicrophone):
            action()
        self.model.voice.start.assert_not_called()
        self.model.selectInput(2)
        self.model.testMicrophone()
        self.assertIn("--input-key", self.model.voice.start.call_args.args[1])

    def test_reordered_or_ambiguous_never_resumes(self):
        self.model.toggleMicrophone()
        self.scan("Other", "G733")
        self.assertFalse(self.model.listeningSession)
        self.scan("G733", "G733")
        self.model.selectInput(1)
        self.model.voice.start.reset_mock()
        self.model.testMicrophone()
        self.model.voice.start.assert_not_called()
        self.model.selectInput(0)
        self.model.testMicrophone()
        self.assertEqual(self.model.voice.start.call_args.args[1][-1], "mic")

    def test_scan_error_and_shutdown(self):
        self.model.toggleMicrophone()
        self.model.scan_error(None)
        self.assertFalse(self.model.listeningSession)
        self.scan("G733")
        self.model.voice.start.reset_mock()
        self.model.testRecognition()
        self.model.voice.start.assert_not_called()
        self.model.selectInput(1)
        self.model.toggleMicrophone()
        self.model.shutdown()
        self.model.next_voice_turn()
        self.model.voice.start.assert_called_once()

    def test_diagnostic_reused_index(self):
        self.model.testMicrophone()
        argv = self.model.voice.start.call_args.args[1][3:]
        self.sd.query_devices.side_effect = None
        self.sd.query_devices.return_value = dict(name="Other", default_samplerate=48000)
        with patch.object(sys, "argv", argv), patch.object(audio_diagnostics, "emit"):
            self.assertEqual(audio_diagnostics.main(), 1)
        self.sd.RawInputStream.assert_not_called()

    def test_normal_diagnostic_and_voice_runtime_recheck(self):
        self.scan("Desk")
        self.model.selectInput(1)
        self.model.testMicrophone()
        argv = self.model.voice.start.call_args.args[1][3:]
        stream = Mock()
        stream.samplerate = 48000
        stream.read.return_value = (bytes(9600), False)
        self.sd.RawInputStream.return_value = MagicMock(device=0)
        self.sd.RawInputStream.return_value.__enter__.return_value = stream
        with patch.object(sys, "argv", argv), patch.object(audio_diagnostics, "emit"):
            self.assertEqual(audio_diagnostics.main(), 0)
        self.assertEqual(self.sd.RawInputStream.call_args.kwargs["device"], 0)
        self.sd.RawInputStream.reset_mock()
        self.model.testRecognition()
        argv = self.model.voice.start.call_args.args[1][3:]
        self.sd.query_hostapis.return_value = [{"name": "MME"}]
        with patch.object(sys, "argv", argv), patch.object(voice_runtime, "emit"):
            self.assertEqual(voice_runtime.main(), 1)
        self.sd.RawInputStream.assert_not_called()

    def test_device_notification_during_active_capture(self):
        self.model.testMicrophone()
        with patch.object(self.model.voice, "state", return_value=hud.QProcess.Running), \
                patch.object(self.model.voice, "kill") as kill, patch.object(self.model, "discover_devices"):
            self.model.inputs_changed()
            kill.assert_called_once()
        self.assertTrue(self.model.cancelled)
        self.scan("G733")
        self.assertEqual(self.model.inputSelection, -1)
        self.model.selectInput(1)
        self.model.testMicrophone()
        self.assertFalse(self.model.cancelled)

    def test_duplicate_during_listening_and_cancel(self):
        self.model.toggleMicrophone()
        self.scan("G733", "g733 ")
        self.assertFalse(self.model.listeningSession)
        self.assertEqual(self.model.inputSelection, -1)
        self.scan("G733")
        self.model.selectInput(1)
        self.model.toggleMicrophone()
        self.model.toggleMicrophone()
        self.assertFalse(self.model.listeningSession)
        self.assertFalse(self.model.resume_timer.isActive())
        self.model.toggleMicrophone()
        self.assertTrue(self.model.listeningSession)

    def test_default_mapper_is_not_a_fixed_input(self):
        for alias in ("Microsoft Sound Mapper - Input", "Primary Sound Capture Driver", "Автоматически"):
            self.scan(alias)
            self.model.selectInput(1)
            self.model.testMicrophone()
            self.model.voice.start.assert_not_called()

    def test_change_between_check_and_stream_start(self):
        self.scan("Desk")
        self.model.selectInput(1)
        self.model.testMicrophone()
        argv = self.model.voice.start.call_args.args[1][3:]
        stream = MagicMock()
        stream.device = 0

        def open_stream(**kwargs):
            self.sd.query_devices.side_effect = lambda: []
            return stream

        self.sd.RawInputStream.side_effect = open_stream
        with patch.object(sys, "argv", argv), patch.object(audio_diagnostics, "emit"):
            self.assertEqual(audio_diagnostics.main(), 1)
        stream.__enter__.assert_not_called()
        stream.close.assert_called_once()

    def test_start_failure_closes_inactive_stream(self):
        self.scan("Desk")
        self.model.selectInput(1)
        self.model.testMicrophone()
        argv = self.model.voice.start.call_args.args[1][3:]
        stream = MagicMock(device=0)
        stream.__enter__.side_effect = OSError("unplugged")
        self.sd.RawInputStream.return_value = stream
        with patch.object(sys, "argv", argv), patch.object(audio_diagnostics, "emit"):
            self.assertEqual(audio_diagnostics.main(), 1)
        stream.close.assert_called_once()

    def test_metrics_only_render_numbers_and_reset(self):
        events = [
            dict(event="listening"),
            dict(event="capture_metrics", frames=24000, sample_rate=48000, peak=902),
            dict(event="voice_window", captured_blocks=120, retained_blocks=5, timeout=True),
            dict(event="whisper_input", frames=8000, sample_rate=16000, message="private"),
        ]
        stream = b"".join(json.dumps(event).encode() + b"\n" for event in events)
        with patch.object(self.model.voice, "readAllStandardOutput", return_value=stream):
            self.model.read_voice()
        self.assertEqual(self.model.audioMetrics,
                         "PCM 500 мс, пик 902  ·  VAD оставил 5/120 блоков (лимит времени)  ·  Whisper 500 мс (16000 Гц)")
        self.assertEqual(self.model.voice_state, "Слушаю")
        self.assertFalse(self.model.hasRecording)
        self.assertFalse(self.model.history)
        self.model.apply_event({"event": "listening"})
        self.model.apply_event({"event": "whisper_input", "frames": "private", "sample_rate": 0})
        self.assertEqual(self.model.audioMetrics, "")
        self.model.voice.start.assert_not_called()
        self.sd.RawInputStream.assert_not_called()
