"""Short diagnostic capture and quiet playback for the HUD."""
import argparse
from io import BytesIO
import sys
import time
import wave
import winreg

from voice_runtime import device_index, emit, input_key, play, read_pcm, synthesize
from voice_activity import rms


def microphone_permissions():
    base = r"Software\Microsoft\Windows\CurrentVersion\CapabilityAccessManager\ConsentStore\microphone"
    values = {}
    for label, hive, suffix in (("machine", winreg.HKEY_LOCAL_MACHINE, ""),
                                 ("user", winreg.HKEY_CURRENT_USER, ""),
                                 ("desktop", winreg.HKEY_CURRENT_USER, r"\NonPackaged")):
        try:
            with winreg.OpenKey(hive, base + suffix) as key:
                value, _ = winreg.QueryValueEx(key, "Value")
            values[label] = value.casefold() if value in ("Allow", "Deny") else "unknown"
        except OSError:
            values[label] = "unknown"
    return values


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=("mic", "speakers", "devices", "tts", "replay", "speak"))
    parser.add_argument("--device", type=int)
    parser.add_argument("--input-key")
    parser.add_argument("--speed", type=float, default=1.0)
    parser.add_argument("--volume", type=float, default=0.6)
    args = parser.parse_args()
    try:
        import sounddevice as sd

        if args.mode == "devices":
            apis = sd.query_hostapis()
            devices = list(sd.query_devices())
            choices = {}
            for direction in ("input", "output"):
                endpoints = [(device["name"], index, "WASAPI" in apis[device["hostapi"]]["name"])
                             for index, device in enumerate(devices) if device[f"max_{direction}_channels"]]
                matches = [item for item in endpoints if item[2]] or endpoints
                choices[direction] = [(name, index) for name, index, _ in matches]
            keys = [input_key(devices, apis, i) for _, i in choices["input"]]
            emit("devices", **choices, input_keys=keys, permissions=microphone_permissions())
        elif args.mode == "mic":
            if args.input_key is not None and args.device is None:
                raise ValueError("Не указан индекс выбранного микрофона.")
            index = args.device if args.device is not None else device_index(sd, "input")
            emit("listening")
            pcm, _, peak, name = read_pcm(sd, index, 3, lambda level: emit("level", peak=level),
                                          expected=args.input_key)
            level = round(rms(pcm), 1)
            if peak < 250:
                emit("device_wait", device=name, peak=peak, rms=level,
                     message=f"Микрофон открыт, полезного сигнала нет · RMS {level} / пик {peak}.")
            else:
                emit("mic_checked", device=name, peak=peak, rms=level,
                     message=f"{name} · RMS {level} / пик {peak}.")
        elif args.mode in ("tts", "replay", "speak"):
            if not 0.75 <= args.speed <= 1.35 or not 0 <= args.volume <= 1:
                raise ValueError("Некорректная скорость или громкость.")
            if args.mode != "replay":
                text = sys.stdin.read(801).strip() if args.mode == "speak" else "Проверка озвучивания Джарвис."
                if not 1 <= len(text) <= 800:
                    raise ValueError("Для озвучки нужно от 1 до 800 символов.")
                started = time.perf_counter()
                wav = synthesize(text, args.speed)
                emit("latency", phase="tts", ms=round((time.perf_counter() - started) * 1000))
            else:
                wav = sys.stdin.buffer.read(6 * 1024 * 1024 + 1)
                if len(wav) > 6 * 1024 * 1024:
                    raise ValueError("Запись превышает лимит.")
            with wave.open(BytesIO(wav), "rb") as source:
                if source.getnchannels() != 1 or source.getsampwidth() != 2:
                    raise ValueError("Требуется монофоническая запись PCM16.")
                emit("speaking")
                name = play(source.readframes(source.getnframes()), source.getframerate(), args.device, args.volume,
                            report=lambda **details: emit("playback_format", **details))
            message = "Ответ озвучен" if args.mode == "speak" else "Звук воспроизведён"
            emit("speaker_checked", device=name, message=message + " через " + name)
        else:
            import numpy as np

            rate = 22050
            samples = np.arange(round(rate * 0.3))
            envelope = np.sin(np.pi * samples / len(samples)) ** 2
            pcm = (1300 * envelope * np.sin(2 * np.pi * 660 * samples / rate)).astype("<i2").tobytes()
            emit("speaking")
            name = play(pcm, rate, args.device)
            emit("speaker_checked", device=name, message="Тестовый сигнал отправлен на " + name)
        return 0
    except Exception as error:
        message = str(error) if isinstance(error, ValueError) else (
            "Аудиоустройство недоступно. Проверьте подключение и настройки Windows."
        )
        emit("error", message=message)
        return 1


if __name__ == "__main__":
    sys.exit(main())
