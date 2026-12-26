"""Opt-in, single-request ElevenLabs adapter. No retries or redirects."""
from http.client import HTTPSConnection
from io import BytesIO
import json
import os
import re
import time
import wave

MAX_AUDIO = 3 * 1024 * 1024
WARNING = "ElevenLabs получит текст ответа. Расходуется квота, возможна оплата."


class Unavailable(ValueError):
    pass


def validate(voice, model):
    if not all(re.fullmatch(r"[A-Za-z0-9_-]{1,64}", field or "") for field in (voice, model)):
        raise Unavailable("Укажите корректные идентификаторы голоса и модели ElevenLabs.")
    if not re.fullmatch(r"[!-~]{1,256}", os.getenv("ELEVENLABS_API_KEY", "")):
        raise Unavailable("Не настроен ключ ElevenLabs.")


def _read(response, limit, deadline):
    data = bytearray()
    while len(data) <= limit:
        chunk = response.read1(min(65536, limit + 1 - len(data)))
        if time.monotonic() >= deadline:
            raise TimeoutError
        if not chunk:
            return bytes(data)
        data.extend(chunk)
    raise Unavailable("Превышен лимит ответа ElevenLabs.")


def _audio(data):
    if data[:4] != b"RIFF" or int.from_bytes(data[4:8], "little") != len(data) - 8:
        raise ValueError
    with wave.open(BytesIO(data), "rb") as wav:
        frames = wav.getnframes()
        if (wav.getframerate(), wav.getnchannels(), wav.getsampwidth(), wav.getcomptype()) != (24000, 1, 2, "NONE"):
            raise ValueError
        if not 0 < frames <= MAX_AUDIO // 2 or len(wav.readframes(frames)) != frames * 2:
            raise ValueError
    return data


def synthesize(text, voice, model):
    validate(voice, model)
    if not text.strip() or len(text) > 800:
        raise Unavailable("Ответ вне лимита ElevenLabs (1–800 символов).")
    try:
        body = json.dumps({"text": text, "model_id": model}, ensure_ascii=False).encode()
        if len(body) > 4096:
            raise Unavailable("Превышен лимит запроса ElevenLabs.")
        deadline = time.monotonic() + 10
        conn = HTTPSConnection("api.elevenlabs.io", timeout=10)
        try:
            conn.request("POST", f"/v1/text-to-speech/{voice}?output_format=wav_24000",
                         body=body, headers={"xi-api-key": os.environ["ELEVENLABS_API_KEY"],
                                             "Content-Type": "application/json", "Accept": "audio/wav"})
            with conn.getresponse() as response:
                if response.status != 200:
                    errors = {401: "Проверьте ключ.", 403: "Доступ запрещён.",
                              429: "Ограничение частоты или параллельных запросов."}
                    reason = errors.get(response.status, "Сервис недоступен.")
                    if response.status in (401, 402, 403, 429):
                        raw = _read(response, 8192, deadline)
                        if response.status == 402 or b'"quota_exceeded"' in raw:
                            reason = "Квота исчерпана."
                    raise Unavailable("ElevenLabs. " + reason)
                mime = response.getheader("Content-Type", "").split(";")[0].strip().lower()
                length = response.getheader("Content-Length")
                if mime not in ("audio/wav", "audio/x-wav", "application/octet-stream"):
                    raise ValueError
                if length is not None and not 0 < int(length) <= MAX_AUDIO:
                    raise ValueError
                data = _read(response, MAX_AUDIO, deadline)
                if length is not None and len(data) != int(length):
                    raise ValueError
                return _audio(data)
        finally:
            conn.close()
    except Unavailable:
        raise
    except TimeoutError:
        raise Unavailable("Истекло время ожидания ElevenLabs.") from None
    except Exception:
        raise Unavailable("Ошибка соединения или некорректный WAV ElevenLabs.") from None
