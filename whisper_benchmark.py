"""Compare installed Whisper models locally on matched Russian fixtures."""
import argparse
import base64
import gc
import json
from pathlib import Path
import re
import subprocess
from threading import Event, Thread
import time

import numpy as np
from faster_whisper import WhisperModel

from whisper_probe import configure_cuda, decode_pcm


PHRASES = (
    "Для чего нужен микрофон?",
    "Открой папку с фотографиями.",
    "Убавь громкость и включи свет.",
)


def words(text):
    return re.findall(r"[а-яё]+", text.casefold().replace("ё", "е"))


def distance(expected, actual):
    previous = list(range(len(actual) + 1))
    for row, left in enumerate(expected, 1):
        current = [row]
        for column, right in enumerate(actual, 1):
            current.append(min(current[-1] + 1, previous[column] + 1,
                               previous[column - 1] + (left != right)))
        previous = current
    return previous[-1]


def fixtures(piper_python):
    root = Path(__file__).resolve().parent
    rng = np.random.default_rng(733)
    for index, phrase in enumerate(PHRASES):
        if index == 0:
            wav = (root / "state/voice-fixture.wav").read_bytes()
        else:
            wav = subprocess.run(
                [str(piper_python), "-B", str(root / "piper_probe.py"), "1"],
                input=phrase.encode("utf-8"), capture_output=True, check=True, timeout=30,
            ).stdout
        clean = decode_pcm(wav)
        yield phrase, "clean", clean
        yield phrase, "quiet_noise", (clean * 0.24 + rng.normal(0, 0.004, len(clean))).astype(np.float32)


def run(model_path, device, compute, corpus, repeats=1):
    started = time.perf_counter()
    model = WhisperModel(str(model_path), device=device, compute_type=compute,
                         cpu_threads=4, local_files_only=True)
    load_ms = round((time.perf_counter() - started) * 1000)
    rows = []
    for iteration in range(repeats):
        for expected, variant, samples in corpus:
            started = time.perf_counter()
            segments, _ = model.transcribe(samples, language="ru", beam_size=3, vad_filter=True)
            actual = " ".join(segment.text.strip() for segment in segments)
            rows.append({"variant": variant, "expected": expected, "actual": actual if variant != "g733" else None,
                         "words": len(words(expected)), "errors": distance(words(expected), words(actual)),
                         "ms": round((time.perf_counter() - started) * 1000), "pass": iteration + 1})
    del model
    gc.collect()
    return {"model": model_path.name, "device": device, "compute": compute, "load_ms": load_ms, "rows": rows}


def vram():
    result = subprocess.run(["nvidia-smi", "--id=0", "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
                            capture_output=True, text=True, timeout=5, check=True)
    return int(result.stdout.splitlines()[0])


def run_gpu(model, corpus):
    baseline = vram()
    samples = [baseline]
    monitor_errors = []
    finished = Event()

    def monitor():
        try:
            while not finished.is_set():
                samples.append(vram())
                finished.wait(0.1)
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            monitor_errors.append(error)

    sampler = Thread(target=monitor)
    sampler.start()
    try:
        result = run(model, "cuda", "int8_float16", corpus, repeats=3)
    finally:
        finished.set()
        sampler.join()
    if monitor_errors:
        raise monitor_errors[0]
    return {**result, "vram_idle_mib": baseline, "vram_peak_mib": max(samples),
            "vram_samples": len(samples)}


def capture_g733(python):
    script = (
        "import sounddevice as sd; from voice_runtime import capture, device_index; "
        "capture(device_index(sd, 'input', True), keep_recording=True, seconds=8)"
    )
    result = subprocess.run([str(python), "-B", "-X", "utf8", "-c", script],
                            cwd=Path(__file__).parent, capture_output=True, timeout=20)
    if result.returncode:
        raise ValueError("G733 did not provide a usable reference recording.")
    events = [json.loads(line) for line in result.stdout.splitlines()]
    recording = next(event for event in events if event["event"] == "recording")
    metrics = next(event for event in events if event["event"] == "capture_metrics")
    return (PHRASES[1], "g733", decode_pcm(base64.b64decode(recording["wav64"]))), metrics


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--small", type=Path, required=True)
    parser.add_argument("--medium", type=Path, required=True)
    parser.add_argument("--piper-python", type=Path, required=True)
    parser.add_argument("--gpu", action="store_true")
    parser.add_argument("--gpu-only", action="store_true")
    parser.add_argument("--capture-python", type=Path)
    parser.add_argument("--capture-delay", type=int, choices=range(31), default=0)
    args = parser.parse_args()
    live = None
    if args.capture_python:
        print(json.dumps({"event": "capture_countdown", "seconds": args.capture_delay}), flush=True)
        time.sleep(args.capture_delay)
        print(json.dumps({"event": "listening"}), flush=True)
        try:
            live, metrics = capture_g733(args.capture_python)
            print(json.dumps(metrics), flush=True)
        except ValueError:
            print(json.dumps({"event": "g733_unavailable"}), flush=True)
    corpus = list(fixtures(args.piper_python))
    if live:
        corpus.append(live)
    if not args.gpu_only:
        for model in (args.small, args.medium):
            print(json.dumps(run(model, "cpu", "int8", corpus), ensure_ascii=False), flush=True)
    if args.gpu or args.gpu_only:
        cuda_directories = configure_cuda()
        for model in (args.small, args.medium):
            try:
                print(json.dumps(run_gpu(model, corpus), ensure_ascii=False), flush=True)
            except (RuntimeError, ValueError, OSError, subprocess.SubprocessError) as error:
                print(json.dumps({"model": model.name, "device": "cuda", "error": str(error)}), flush=True)


if __name__ == "__main__":
    main()
