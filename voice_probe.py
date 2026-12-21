"""Local fixture recognition and bounded in-memory G733 microphone probe."""
from array import array
import argparse
import json
from pathlib import Path
import sys

from vosk import KaldiRecognizer, Model, SetLogLevel


ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT.parent / "experiments"))
from recognize_question import recognize


def microphone(model_path):
    import sounddevice as sd

    host_apis = sd.query_hostapis()
    devices = [
        (index, device) for index, device in enumerate(sd.query_devices())
        if device["max_input_channels"] > 0 and "g733" in device["name"].casefold()
    ]
    devices.sort(key=lambda item: "WASAPI" not in host_apis[item[1]["hostapi"]]["name"])
    if not devices:
        return {"status": "WAITING_FOR_DEVICE", "reason": "Вход Logitech G733 не найден."}
    for index, device in devices:
        rate = int(device["default_samplerate"])
        try:
            with sd.RawInputStream(device=index, samplerate=rate, channels=1, dtype="int16") as stream:
                pcm, overflow = stream.read(rate * 4)
                pcm = bytes(pcm)
        except sd.PortAudioError:
            continue
        samples = array("h", pcm)
        peak = max(map(abs, samples), default=0)
        if overflow or peak < 250:
            return {"status": "WAITING_FOR_DEVICE", "reason": "Вход найден, но полезный сигнал не получен.",
                    "device": device["name"], "peak": peak}
        recognizer = KaldiRecognizer(Model(str(model_path)), rate)
        recognizer.AcceptWaveform(pcm)
        text = json.loads(recognizer.FinalResult()).get("text", "").strip()
        if not text:
            return {"status": "WAITING_FOR_DEVICE", "reason": "Сигнал есть, русская речь не распознана.",
                    "device": device["name"], "peak": peak}
        return {"status": "SPEECH", "device": device["name"], "peak": peak, "words": len(text.split())}
    return {"status": "WAITING_FOR_DEVICE", "reason": "Вход G733 найден, открыть устройство не удалось."}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=("fixture", "microphone"))
    parser.add_argument("model", type=Path)
    args = parser.parse_args()
    SetLogLevel(-1)
    if args.mode == "microphone":
        result = microphone(args.model)
    else:
        fixture = ROOT / "state" / "voice-fixture.wav"
        if not fixture.is_file():
            parser.error("place a local state/voice-fixture.wav before fixture recognition")
        result = {"text": recognize(args.model, fixture)}
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
