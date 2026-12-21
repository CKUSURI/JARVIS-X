import io
import sys
import unittest
from unittest.mock import MagicMock, patch
import wave

try:
    import numpy as np
except ImportError:
    np = None

import voice_runtime


@unittest.skipIf(np is None, "NumPy is installed in the voice runtime")
class AudioRateTests(unittest.TestCase):
    def tone(self, rate):
        return (9000 * np.sin(2 * np.pi * 440 * np.arange(rate) / rate)).astype("<i2")

    def assert_pitch(self, samples):
        self.assertEqual(int(np.argmax(np.abs(np.fft.rfft(samples)))), 440)

    def test_whisper_resamples_audio_instead_of_relabeling_it(self):
        from whisper_probe import decode_pcm

        with io.BytesIO() as data:
            with wave.open(data, "wb") as wav:
                wav.setparams((1, 2, 48000, 0, "NONE", "not compressed"))
                wav.writeframes(self.tone(48000).tobytes())
            samples = decode_pcm(data.getvalue())
        self.assertEqual(len(samples), 16000)
        self.assert_pitch(samples)

    def test_playback_keeps_duration_and_pitch_at_the_endpoint_rate(self):
        for source_rate, output_rate in ((48000, 48000), (16000, 48000), (48000, 44100)):
            with self.subTest(source_rate=source_rate, output_rate=output_rate):
                sound = MagicMock()
                sound.query_devices.return_value = {"name": "WASAPI", "default_samplerate": output_rate,
                                                    "max_output_channels": 2}
                stream = sound.RawOutputStream.return_value.__enter__.return_value
                stream.samplerate = output_rate
                stream.write.return_value = False
                with patch.dict(sys.modules, {"sounddevice": sound}):
                    voice_runtime.play(self.tone(source_rate).tobytes(), source_rate, index=2)
                sound.RawOutputStream.assert_called_once_with(device=2, samplerate=output_rate,
                                                             channels=2, dtype="int16")
                samples = np.frombuffer(stream.write.call_args.args[0], dtype="<i2").reshape(-1, 2)
                self.assertEqual(len(samples), output_rate)
                np.testing.assert_array_equal(samples[:, 0], samples[:, 1])
                self.assert_pitch(samples[:, 0])

    def test_wasapi_callback_reassembles_packets_without_dropping_samples(self):
        sound = MagicMock()
        sound.query_devices.return_value = {"name": "Logitech G733", "default_samplerate": 48000,
                                            "hostapi": 2}
        sound.query_hostapis.return_value = {"name": "Windows WASAPI"}
        stream = MagicMock(samplerate=48000)
        stream.__enter__.return_value = stream
        pcm = self.tone(48000).tobytes()[:9600]

        def open_stream(**options):
            callback = options["callback"]
            status = MagicMock(input_overflow=False)
            for offset in range(0, len(pcm), 600):
                callback(pcm[offset:offset + 600], 300, None, status)
            return stream

        sound.RawInputStream.side_effect = open_stream
        result, rate, _, _ = voice_runtime.read_pcm(sound, 31, 0.1)
        self.assertEqual((result, rate), (pcm, 48000))
        stream.read.assert_not_called()
