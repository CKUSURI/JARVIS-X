"""Decode one local WAV with the installed multilingual Whisper model."""
from io import BytesIO
import argparse
import json
import os
from pathlib import Path
import sys
import wave

import numpy as np

def configure_cuda():
    root = Path(__file__).resolve().parent / "state" / "whisper-gpu" / "nvidia"
    directories = [root / library / "bin" for library in ("cublas", "cudnn", "cuda_runtime")]
    directories = [directory for directory in directories if directory.is_dir()]
    os.environ["PATH"] = os.pathsep.join([*map(str, directories), os.environ.get("PATH", "")])
    return [os.add_dll_directory(str(directory)) for directory in directories] if os.name == "nt" else []


def decode_pcm(source):
    with wave.open(BytesIO(source), "rb") as wav:
        rate = wav.getframerate()
        if wav.getnchannels() != 1 or wav.getsampwidth() != 2 or not 8000 <= rate <= 192000:
            sys.exit("Expected mono PCM16 at 8–192 kHz.")
        pcm = np.frombuffer(wav.readframes(wav.getnframes()), dtype="<i2")
    if not len(pcm):
        raise ValueError("Empty WAV.")
    if rate != 16000:
        if rate > 16000:
            # Low-pass before decimation: linear interpolation alone aliases G733's high frequencies.
            taps = np.arange(-63, 64, dtype=np.float64)
            cutoff = 7400 / rate
            kernel = 2 * cutoff * np.sinc(2 * cutoff * taps) * np.hamming(len(taps))
            padded = np.pad(pcm, (63, 63), mode="edge")
            pcm = np.convolve(padded, kernel / kernel.sum(), mode="valid")
        positions = np.arange(round(len(pcm) * 16000 / rate)) * rate / 16000
        pcm = np.interp(positions, np.arange(len(pcm)), pcm)
    return pcm.astype(np.float32) / 32768


if __name__ == "__main__":
    from faster_whisper import WhisperModel

    parser = argparse.ArgumentParser()
    parser.add_argument("model", type=Path)
    parser.add_argument("--already-gated", action="store_true")
    parser.add_argument("--jarvis-hint", action="store_true")
    parser.add_argument("--device", choices=("cpu", "cuda"), default="cpu")
    args = parser.parse_args()
    model_path = args.model.resolve(strict=True)
    if not (model_path / "model.bin").is_file() or not (model_path / "tokenizer.json").is_file():
        sys.exit("Local Whisper weights or tokenizer not found.")
    source = sys.stdin.buffer.read(6 * 1024 * 1024 + 1)
    if not source or len(source) > 6 * 1024 * 1024:
        sys.exit("Expected a WAV file of up to 6 MiB.")
    samples = decode_pcm(source)
    cuda_directories = configure_cuda() if args.device == "cuda" else []
    model = WhisperModel(str(model_path), device=args.device,
                         compute_type="int8_float16" if args.device == "cuda" else "int8",
                         cpu_threads=4, local_files_only=True)
    options = {"hotwords": "Джарвис, калькулятор"} if args.jarvis_hint else {}
    segments, _ = model.transcribe(samples, language="ru", beam_size=3, vad_filter=not args.already_gated, **options)
    print(json.dumps({"text": " ".join(segment.text.strip() for segment in segments),
                      "sample_rate": 16000, "frames": len(samples)}, ensure_ascii=False))
