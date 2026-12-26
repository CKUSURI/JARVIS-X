import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch
import wave

import eleven_tts as tts
import voice_runtime as runtime


def fixture(rate=24000):
    buf = io.BytesIO()
    with wave.open(buf, "wb") as stream:
        stream.setparams((1, 2, rate, 0, "NONE", ""))
        stream.writeframes(bytes(48))
    return buf.getvalue()


class ElevenTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, ELEVENLABS_API_KEY="synthetic"))
        self.connect = self.enterContext(patch.object(tts, "HTTPSConnection"))
        self.conn = self.connect.return_value
        self.response = MagicMock()
        self.conn.getresponse.return_value.__enter__.return_value = self.response
        self.reply(fixture())

    def reply(self, data, status=200, mime="audio/wav"):
        self.response.status = status
        self.response.getheader.side_effect = {"Content-Type": mime}.get
        self.response.read1.side_effect = io.BytesIO(data).read1

    def test_entry(self):
        with tempfile.TemporaryDirectory() as tmp:
            src, dest = Path(tmp)/"source.wav", Path(tmp)/"out.wav"
            src.write_bytes(fixture())
            args = ["voice_runtime.py", "--wav", str(src), "--local", "--output", str(dest)]
            flags = ["--elevenlabs-send-answer", "--eleven-voice", "test", "--eleven-model", "model"]
            with patch.object(runtime, "transcribe", return_value="private"), patch.object(
                runtime, "respond", return_value={"answer": "Привет", "source": "local"}
            ), patch.object(runtime, "emit") as emit, patch.object(runtime, "synthesize", return_value=fixture()) as piper:
                with patch.object(sys, "argv", args):
                    self.assertEqual(runtime.main(), 0)
                self.connect.assert_not_called()
                dest.unlink()
                with patch.object(sys, "argv", args + flags):
                    self.assertEqual(runtime.main(), 0)
                piper.assert_called_once()
                emit.assert_any_call("tts_warning", message=tts.WARNING)
                self.assertEqual(dest.read_bytes(), fixture())
                self.connect.assert_called_once_with("api.elevenlabs.io", timeout=10)
                call = self.conn.request.call_args
                self.assertEqual(call.args, ("POST", "/v1/text-to-speech/test?output_format=wav_24000"))
                self.assertEqual(json.loads(call.kwargs["body"]), {"text": "Привет", "model_id": "model"})
                self.assertEqual(call.kwargs["headers"]["xi-api-key"], "synthetic")

    def test_reject_before_connection(self):
        for text, voice in (("x"*801, "test"), ("a"+"\x01"*799, "test"), ("a", "../path")):
            self.assertRaises(tts.Unavailable, tts.synthesize, text, voice, "model")
        os.environ.pop("ELEVENLABS_API_KEY")
        self.assertRaises(tts.Unavailable, tts.synthesize, "x", "test", "model")
        self.connect.assert_not_called()

    def test_errors(self):
        for status, reason in [(401, "ключ"), (403, "запрещён"), (429, "частоты"), (302, "недоступен"),
                               (402, "Квота"), (500, "недоступен")]:
            self.reply(b"synthetic private", status)
            with self.assertRaisesRegex(tts.Unavailable, reason) as caught:
                tts.synthesize("private", "test", "model")
            self.assertNotIn("private", str(caught.exception))
        self.assertEqual(self.conn.request.call_count, 6)
        self.reply(b'{"detail":{"status":"quota_exceeded"}}', 401)
        self.assertRaisesRegex(tts.Unavailable, "Квота", tts.synthesize, "x", "test", "model")
        self.conn.request.side_effect = TimeoutError("synthetic")
        self.assertRaisesRegex(tts.Unavailable, "время", tts.synthesize, "x", "test", "model")
        self.assertEqual(self.conn.close.call_count, 8)

    def test_bad_audio(self):
        for data in (fixture(8000), fixture()[:-1], bytes(tts.MAX_AUDIO+1), b"invalid"):
            self.reply(data)
            self.assertRaises(tts.Unavailable, tts.synthesize, "x", "test", "model")
        self.reply(fixture(), mime="text/html")
        self.assertRaises(tts.Unavailable, tts.synthesize, "x", "test", "model")
