import unittest
from unittest.mock import Mock, patch

from voice_activity import SpeechGate
import voice_runtime


class SpeechGateTests(unittest.TestCase):
    def test_quiet_pause_and_end_of_speech(self):
        gate = SpeechGate()
        quiet = b"\x20\x00" * 1600
        speech = b"\x00\x04" * 1600
        for _ in range(10):
            self.assertFalse(gate.feed(quiet))
        self.assertFalse(gate.frames)
        self.assertFalse(gate.feed(speech))
        self.assertFalse(gate.feed(speech))
        self.assertTrue(gate.frames)
        for _ in range(6):
            self.assertFalse(gate.feed(quiet))
        self.assertFalse(gate.feed(speech))
        for _ in range(9):
            self.assertFalse(gate.feed(quiet))
        self.assertTrue(gate.feed(quiet))

    def test_pre_roll_retains_quiet_onset_before_trigger(self):
        gate = SpeechGate()
        quiet_onset = b"\x60\x00" * 1600
        loud = b"\x00\x04" * 1600
        for _ in range(10):
            gate.feed(quiet_onset)
        gate.feed(loud)
        gate.feed(loud)
        self.assertEqual(gate.frames, [quiet_onset] * 5 + [loud] * 2)

    def test_barge_in_samples_only_after_output_closes(self):
        events = []
        sound = Mock()
        rate = 16000
        speech = b"\x00\x04" * 4800
        with patch.dict(voice_runtime.sys.modules, {"sounddevice": sound}):
            with patch.object(voice_runtime, "play", side_effect=lambda *args: events.append("played") or "G733"):
                with patch.object(voice_runtime.time, "sleep", side_effect=lambda _: events.append("guard")):
                    with patch.object(voice_runtime, "read_pcm",
                                      side_effect=lambda *args: (events.append("input") or speech, rate, 1024, "G733")):
                        self.assertEqual(voice_runtime.playback(b"\0" * (rate * 8), rate, 1, 0.6, 2),
                                         ("G733", True))
        self.assertEqual(events, ["played", "guard", "input"])
