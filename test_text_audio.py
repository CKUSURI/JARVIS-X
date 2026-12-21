import unittest
from unittest.mock import patch

from assistant import respond
from text_audio import audio_from_text


class TextAudioTests(unittest.TestCase):
    def test_voice_routes_media_and_readback_but_keeps_settings_in_hud(self):
        with patch("text_audio.volume_action", return_value=(32, False, True)) as volume, patch(
            "text_audio.media_action", return_value={"status": "ok", "playback": "Paused"},
        ) as media, patch("text_audio.outputs") as outputs, patch("assistant.ollama_reply") as model:
            self.assertIn("32%", respond("Джарвис, какая громкость?", voice_control=True)["answer"])
            self.assertEqual(respond("Джарвис, пауза", voice_control=True)["status"], "ok")
            for phrase in ("Сделай звук потише", "Отключи звук", "Громкость 40%", "Выбери выход Realtek"):
                self.assertEqual(respond(phrase, voice_control=True)["status"], "blocked")
            volume.assert_called_once_with("read", None)
            media.assert_called_once_with("pause")
            outputs.assert_not_called()
            model.assert_not_called()

    def test_numeric_commands_use_text_route_and_verify_readback(self):
        with patch("text_audio.volume_action", return_value=(32, False, True)) as apply:
            self.assertEqual(respond("Джарвис, громкость на 32 процента", text_control=True)["status"], "ok")
            apply.assert_called_once_with("volume", 32)
        with patch("text_audio.volume_action", return_value=(74, False, False)) as apply:
            self.assertEqual(audio_from_text("Поставь громкость на 89%")["status"], "unconfirmed")
            self.assertEqual(audio_from_text("Поставь громкость на 101%")["status"], "clarify")
            apply.assert_called_once_with("volume", 89)

    def test_muting_is_explicit_and_unavailable_output_is_reported(self):
        with patch("text_audio.volume_action", return_value=(50, True, True)) as apply:
            self.assertIn("звук отключён", audio_from_text("Отключи звук")["answer"])
            apply.assert_called_once_with("mute", True)
        with patch("text_audio.outputs", side_effect=OSError):
            self.assertEqual(audio_from_text("Выбери выход Realtek")["status"], "unavailable")

    def test_media_action_requires_confirmation_from_session(self):
        with patch("text_audio.media_action", return_value={"status": "unconfirmed"}) as media:
            self.assertEqual(audio_from_text("Следующий трек")["status"], "unconfirmed")
            media.assert_called_once_with("next")
        with patch("text_audio.media_action", return_value={"status": "ok", "playback": "Paused"}):
            self.assertIn("пауза", audio_from_text("Пауза")["answer"])
