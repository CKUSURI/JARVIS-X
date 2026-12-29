"""One bounded Russian voice turn for CLI and HUD."""
import argparse
from array import array
from contextlib import ExitStack
import base64
import hashlib
from io import BytesIO
import json
import logging
from logging.handlers import RotatingFileHandler
import math
import os
from pathlib import Path
from queue import Empty, SimpleQueue
import subprocess
import sys
import time
from uuid import uuid4
import wave

from assistant import LocalModelUnavailable, default_primary, respond
from voice_activity import SpeechGate, rms


ROOT = Path(__file__).resolve().parent


def silent_wav(duration=0.1, sample_rate=16000):
    """Build a short in-memory PCM WAV for deterministic UI and unit checks."""
    buffer = BytesIO()
    with wave.open(buffer, "wb") as target:
        target.setparams((1, 2, sample_rate, 0, "NONE", "not compressed"))
        target.writeframes(b"\0\0" * int(duration * sample_rate))
    return buffer.getvalue()
LIMIT = 6 * 1024 * 1024
MODEL_UNAVAILABLE_EXIT = 4
SPEECH_UNAVAILABLE_EXIT = 5


class NoSpeech(ValueError):
    pass


def emit(event, **details):
    print(json.dumps({"event": event, **details}, ensure_ascii=False), flush=True)


def record_voice_route(text, result, **diagnostics):
    tool = result.get("action")
    provider = result.get("source")
    details = {
        "recognized": text, "tool": tool, "result": result.get("status", "ok"),
        "provider": provider,
        "reason": "local_tool" if tool else "no_local_intent",
        "fallback_reason": result.get("fallback_reason"),
        **diagnostics,
    }
    try:
        destination = ROOT / "state" / "voice-routing.jsonl"
        destination.parent.mkdir(exist_ok=True)
        handler = RotatingFileHandler(destination, maxBytes=256 * 1024, backupCount=1, encoding="utf-8")
        try:
            handler.setFormatter(logging.Formatter(
                '{"time":"%(asctime)s","route":%(message)s}', datefmt="%Y-%m-%dT%H:%M:%S%z",
            ))
            handler.emit(logging.LogRecord(__name__, logging.INFO, __file__, 0,
                                           json.dumps(details, ensure_ascii=False), (), None))
        finally:
            handler.close()
    except OSError:
        emit("routing_log_error")


def device_index(sd, direction, require_g733=False):
    key = f"max_{direction}_channels"
    api = sd.query_hostapis()
    matches = [
        (index, device) for index, device in enumerate(sd.query_devices())
        if device[key] and "g733" in device["name"].casefold()
    ]
    if matches:
        return min(matches, key=lambda item: "WASAPI" not in api[item[1]["hostapi"]]["name"])[0]
    if require_g733:
        return -1
    return sd.default.device[0 if direction == "input" else 1]


def input_key(devices, apis, index):
    """A conservative PortAudio fingerprint, not a persistent hardware ID."""
    device = devices[index]
    name = device["name"].strip().casefold()
    api = apis[device["hostapi"]]["name"]
    # Diagnostics exposes WASAPI inputs preferentially, otherwise all host APIs.
    inputs = [d for d in devices if d["max_input_channels"]]
    visible = [d for d in inputs if "WASAPI" in apis[d["hostapi"]]["name"]] or inputs
    matches = [d for d in visible if d["name"].strip().casefold() == name]
    # These aliases route to a changing system default, not a fixed input.
    if name in {"автоматически", "default", "primary sound capture driver",
                "microsoft sound mapper - input"}:
        return None
    if not name or not api or matches != [device]:
        return None
    fields = [index, device["name"], api, device["max_input_channels"], device["default_samplerate"]]
    return hashlib.sha256(json.dumps(fields).encode()).hexdigest()


def verify_input(sd, index, expected):
    try:
        devices = list(sd.query_devices())
        if (index is not None and 0 <= index < len(devices) and expected
                and input_key(devices, sd.query_hostapis(), index) == expected):
            return devices[index]
    except Exception:
        pass
    raise ValueError("Микрофон изменился или недоступен. Выберите вход заново.")


def read_pcm(sd, index, seconds, on_level=None, gate=None, *, expected=None):
    if index is None or index < 0:
        raise ValueError("Микрофон недоступен. Можно проверить готовый WAV.")
    device = verify_input(sd, index, expected) if expected is not None else sd.query_devices(index, "input")
    rate = int(device["default_samplerate"])
    chunks = []
    peak = 0
    options = {}
    packets = SimpleQueue()
    if "g733" in device["name"].casefold() and "hostapi" in device:
        api = sd.query_hostapis(device["hostapi"])["name"]
        if "WASAPI" in api:
            # PortAudio's blocking WASAPI reads on this endpoint deliver frames too slowly.
            def receive(data, frames, timing, status):
                packets.put((bytes(data), status.input_overflow))

            options["callback"] = receive
    opened = sd.RawInputStream(device=index, samplerate=rate, channels=1, dtype="int16", **options)
    with ExitStack() as stack:
        # RawInputStream opens inactive. __exit__ won't run if __enter__ fails.
        try:
            if expected is not None:
                if opened.device != index:
                    raise ValueError("Индекс микрофона изменился. Выберите вход заново.")
                verify_input(sd, index, expected)
            stream = stack.enter_context(opened)
        except Exception:
            opened.close()
            raise
        rate = round(stream.samplerate)
        pending = bytearray()
        block_bytes = 2 * (rate // 10)
        for _ in range(round(seconds * 10)):
            if options:
                try:
                    while len(pending) < block_bytes:
                        data, overflow = packets.get(timeout=2)
                        if overflow:
                            raise ValueError("Вход пропустил часть записи. Повторите пробу.")
                        pending.extend(data)
                except Empty:
                    raise ValueError("Поток микрофона не передаёт звук.") from None
                block = bytes(pending[:block_bytes])
                del pending[:block_bytes]
            else:
                frames, overflow = stream.read(rate // 10)
                if overflow:
                    raise ValueError("Вход пропустил часть записи. Повторите пробу.")
                block = bytes(frames)
            chunks.append(block)
            level = max(map(abs, array("h", block)), default=0)
            peak = max(peak, level)
            if on_level is not None:
                on_level(level)
            if gate is not None and gate.feed(block):
                break
    if gate is not None:
        chunks = gate.frames or chunks
    return b"".join(chunks), rate, peak, device["name"]


def capture(index=None, use_vad=False, keep_recording=False, seconds=5, *, expected=None):
    import sounddevice as sd

    if index is None:
        index = device_index(sd, "input")
    emit("listening")
    gate = SpeechGate() if use_vad else None
    if gate:
        pcm, rate, peak, _ = read_pcm(sd, index, 12, lambda level: emit("level", peak=level), gate, expected=expected)
    else:
        pcm, rate, peak, _ = read_pcm(sd, index, seconds, lambda level: emit("level", peak=level), expected=expected)
    samples = array("h", pcm)
    if samples:
        rms = math.sqrt(sum(sample * sample for sample in samples) / len(samples))
        emit("capture_metrics", frames=len(samples), sample_rate=rate, peak=peak, rms=round(rms, 2),
             peak_dbfs=round(20 * math.log10(peak / 32768), 2) if peak else None,
             rms_dbfs=round(20 * math.log10(rms / 32768), 2) if rms else None)
    buffer = BytesIO()
    with wave.open(buffer, "wb") as target:
        target.setparams((1, 2, rate, 0, "NONE", "not compressed"))
        target.writeframes(pcm)
    wav = buffer.getvalue()
    if keep_recording and len(wav) <= LIMIT:
        emit("recording", wav64=base64.b64encode(wav).decode("ascii"))
    if gate is not None:
        emit("voice_window", captured_blocks=gate.frames_seen, retained_blocks=len(gate.frames),
             timeout=gate.frames_seen == 120 and gate.quiet < 10)
    if peak < 250 or (gate is not None and not gate.frames):
        raise NoSpeech("Микрофон открыт, но полезный сигнал не получен.")
    return wav


def transcribe(source, already_gated=False, *, jarvis_hint=False, diagnostics=None, gigaam=None):
    if gigaam is not None:
        from gigaam_probe import validate_wav
        try:
            validate_wav(source)
        except ValueError:
            raise ValueError("Нужен полный WAV, моно PCM16, 8–192 кГц.") from None
        try:
            probe = subprocess.run(
                [sys.executable, "-B", str(ROOT / "gigaam_probe.py"), str(gigaam)],
                input=source, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                timeout=15, cwd=ROOT, creationflags=subprocess.CREATE_NO_WINDOW,
            )
            value = json.loads(probe.stdout) if not probe.returncode else None
            if isinstance(value, str) and value.strip() and len(value) <= 4096:
                emit("stt_backend", device="cpu", model="gigaam-v4")
                return value.strip()
        except (OSError, subprocess.TimeoutExpired, ValueError, RecursionError):
            pass
        emit("stt_fallback", message="GigaAM не дал результата. Пробую локальный Whisper.")

    python = os.environ.get("JARVIS_WHISPER_PYTHON")
    model = os.environ.get("JARVIS_WHISPER_MODEL")
    if not python or not model:
        raise ValueError("Укажите локальные JARVIS_WHISPER_PYTHON и JARVIS_WHISPER_MODEL.")
    def recognize(path, device):
        result = subprocess.run(
            [python, "-B", "-X", "utf8", str(ROOT / "whisper_probe.py"), path, "--device", device,
             *(["--jarvis-hint"] if jarvis_hint else []),
             *(["--already-gated"] if already_gated else [])],
            input=source, capture_output=True, timeout=15 if device == "cuda" else 30, cwd=ROOT,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        if result.returncode:
            raise RuntimeError("Whisper subprocess failed.")
        decoded = json.loads(result.stdout)
        if not isinstance(decoded, dict) or not isinstance(decoded.get("text"), str):
            raise ValueError("Invalid Whisper response.")
        if "frames" in decoded and "sample_rate" in decoded:
            emit("whisper_input", frames=decoded["frames"], sample_rate=decoded["sample_rate"])
        return decoded["text"].strip()

    gpu_model = os.environ.get("JARVIS_WHISPER_GPU_MODEL")
    text = None
    if gpu_model:
        try:
            text = recognize(gpu_model, "cuda")
            if diagnostics is not None:
                diagnostics["stt_device"] = "cuda"
            emit("stt_backend", device="cuda", model=Path(gpu_model).name)
        except (RuntimeError, ValueError, KeyError, OSError, subprocess.TimeoutExpired):
            if diagnostics is not None:
                diagnostics["stt_fallback"] = True
            emit("stt_backend", device="cpu", model=Path(model).name, fallback=True)
    if text is None:
        try:
            text = recognize(model, "cpu")
            if diagnostics is not None:
                diagnostics["stt_device"] = "cpu"
            if not gpu_model:
                emit("stt_backend", device="cpu", model=Path(model).name)
        except (RuntimeError, ValueError, KeyError, OSError, subprocess.TimeoutExpired):
            raise ValueError("Локальный Whisper не смог распознать запись.") from None
    if not text:
        raise NoSpeech("Речь не распознана.")
    return text


def synthesize(text, speed=1.0, *, deterministic=False):
    python = os.environ.get("JARVIS_PIPER_PYTHON") or str(
        ROOT.parent / "experiments" / ".venv-cosyvoice" / "Scripts" / "python.exe"
    )
    result = subprocess.run(
        [python, "-B", "-X", "utf8", str(ROOT / "piper_probe.py"), str(speed),
         *(["--deterministic"] if deterministic else [])],
        input=text[:800].encode("utf-8"), capture_output=True, timeout=30, cwd=ROOT,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    if result.returncode:
        raise ValueError("Локальная озвучка Piper недоступна.")
    return result.stdout


def play(pcm, rate, index=None, volume=1.0, *, report=None):
    import numpy as np
    import sounddevice as sd

    if index is None:
        index = device_index(sd, "output")
    if index is None or index < 0:
        raise ValueError("Устройство воспроизведения недоступно.")
    device = sd.query_devices(index, "output")
    output_rate = int(device["default_samplerate"])
    samples = np.frombuffer(pcm, dtype="<i2")
    if output_rate != rate:
        positions = np.arange(round(len(samples) * output_rate / rate)) * rate / output_rate
        samples = np.interp(positions, np.arange(len(samples)), samples).astype(np.int16)
    if volume != 1.0:
        samples = (samples * volume).astype(np.int16)
    if not len(samples):
        raise ValueError("Запись пуста.")
    if report is not None:
        report(source_rate=rate, source_frames=len(pcm) // 2, sample_rate=output_rate, frames=len(samples))
    channels = min(2, device["max_output_channels"])
    with sd.RawOutputStream(device=index, samplerate=output_rate, channels=channels, dtype="int16") as stream:
        if round(stream.samplerate) != output_rate:
            raise ValueError("Устройство вывода открылось с неожиданной частотой.")
        data = np.repeat(samples, channels) if channels > 1 else samples
        if stream.write(data.astype("<i2", copy=False).tobytes()):
            raise ValueError("Выход пропустил часть записи. Повторите воспроизведение.")
    return device["name"]


def playback(pcm, rate, output_index, volume, input_index=None, *, expected=None):
    if input_index is None:
        return play(pcm, rate, output_index, volume), False
    import sounddevice as sd

    guard = {} if expected is None else {"expected": expected}
    step = rate * 2 * 2  # two seconds of PCM16
    for offset in range(0, len(pcm), step):
        device = play(pcm[offset:offset + step], rate, output_index, volume)
        if offset + step >= len(pcm):
            return device, False
        # Never sample an open playback stream. Leave a guard gap for the headset buffer.
        time.sleep(0.20)
        captured, sample_rate, _, _ = read_pcm(sd, input_index, 0.3, **guard)
        frame_bytes = (sample_rate // 10) * 2
        if sum(rms(captured[i:i + frame_bytes]) >= 220 for i in range(0, len(captured), frame_bytes)) >= 2:
            return device, True
    return "", False


def validate_context(history):
    if not isinstance(history, list) or len(history) > 12 or len(history) % 2:
        raise ValueError("Недопустимый контекст сеанса.")
    for index, item in enumerate(history):
        role = "assistant" if index % 2 else "user"
        if (not isinstance(item, dict) or item.get("role") != role
                or not isinstance(item.get("content"), str) or len(item["content"]) > 1500):
            raise ValueError("Недопустимая реплика в контексте.")
    return history


def context_from_stdin():
    raw = sys.stdin.read(224001)
    if len(raw) > 224000:
        raise ValueError("Контекст сеанса слишком большой.")
    payload = json.loads(raw)
    if isinstance(payload, list):
        return validate_context(payload), [], ""
    if not isinstance(payload, dict) or payload.keys() not in ({"local", "cloud"}, {"local", "cloud", "previous_reply"}):
        raise ValueError("Недопустимый формат контекста сеанса.")
    reply = payload.get("previous_reply", "")
    if not isinstance(reply, str) or len(reply) > 800:
        raise ValueError("Недопустимый ответ для повтора.")
    return validate_context(payload["local"]), validate_context(payload["cloud"]), reply


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--wav", type=Path)
    source.add_argument("--microphone", action="store_true")
    parser.add_argument("--voice-commands", action="store_true", help="Применить правила голосового режима к локальному WAV")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--play", action="store_true")
    parser.add_argument("--input-device", type=int)
    parser.add_argument("--output-device", type=int)
    parser.add_argument("--input-key")
    parser.add_argument("--input-name")
    parser.add_argument("--output-name")
    parser.add_argument("--local", action="store_true")
    parser.add_argument("--g733", action="store_true", help="Требовать вход и выход Logitech G733")
    parser.add_argument("--vad", action="store_true")
    parser.add_argument("--gigaam", type=Path, help="Локальный каталог GigaAM v4 для --wav --stt-only")
    parser.add_argument("--stt-only", action="store_true")
    parser.add_argument("--jarvis-hint", action="store_true")
    parser.add_argument("--keep-recording", action="store_true")
    parser.add_argument("--omit-transcript", action="store_true")
    parser.add_argument("--context-stdin", action="store_true")
    parser.add_argument("--barge-in", action="store_true")
    parser.add_argument("--speed", type=float, default=1.0)
    parser.add_argument("--volume", type=float, default=1.0)
    parser.add_argument("--qwen-local", action="store_true",
                        help="Локальный Qwen3-TTS с собственным или разрешённым образцом")
    args = parser.parse_args()
    if args.gigaam is not None and (not args.wav or not args.stt_only or args.voice_commands):
        parser.error("--gigaam доступен только для --wav --stt-only без команд.")
    if args.qwen_local and (args.speed != 1 or args.stt_only or args.voice_commands):
        parser.error("--qwen-local требует обычную скорость и режим ответа.")
    if args.voice_commands and (not args.wav or not args.local or args.play):
        parser.error("--voice-commands требует --wav и --local и работает без воспроизведения.")
    result = None
    diagnostics = {}
    try:
        if not 0.75 <= args.speed <= 1.35 or not 0 <= args.volume <= 1:
            raise ValueError("Некорректная скорость или громкость.")
        if args.barge_in and not (args.g733 and args.microphone and args.play):
            raise ValueError("Прерывание доступно только в голосовом режиме Logitech G733.")
        history, cloud_history, previous_reply = context_from_stdin() if args.context_stdin else (None, None, "")
        if args.input_key is not None and args.input_device is None:
            raise ValueError("Не указан индекс выбранного микрофона.")
        if args.input_name or args.output_name:
            import sounddevice as sd

            for direction, index, name in (("input", args.input_device, args.input_name),
                                           ("output", args.output_device, args.output_name)):
                if name and (index is None or index < 0 or sd.query_devices(index, direction)["name"] != name):
                    raise ValueError("Выбранное аудиоустройство изменилось. Обновите список устройств в HUD.")
        if args.g733:
            import sounddevice as sd

            for direction in (("input", "output") if args.play else ("input",)):
                field = direction + "_device"
                index = getattr(args, field)
                if index is None:
                    index = device_index(sd, direction, require_g733=True)
                if index < 0 or "g733" not in sd.query_devices(index, direction)["name"].casefold():
                    raise ValueError("Выберите доступный вход и выход Logitech G733.")
                setattr(args, field, index)
        if args.wav:
            with args.wav.open("rb") as stream:
                data = stream.read(LIMIT + 1)
            if len(data) > LIMIT:
                raise ValueError("WAV превышает лимит 6 МиБ.")
        else:
            data = capture(args.input_device, use_vad=args.vad, keep_recording=args.keep_recording,
                           expected=args.input_key)
        emit("recognizing")
        started = time.perf_counter()
        capture_end = started
        text = transcribe(data, already_gated=args.microphone and args.vad, jarvis_hint=args.microphone or args.jarvis_hint,
                          diagnostics=diagnostics if args.microphone and args.play else None, gigaam=args.gigaam)
        route_text = "[текст скрыт]" if args.omit_transcript else text
        emit("latency", phase="stt", ms=round((time.perf_counter() - started) * 1000))
        if args.stt_only:
            emit("recognized", question=text, message="Распознавание завершено.")
            return 0
        emit("thinking", question=text)
        primary = None if args.local else default_primary()
        started = time.perf_counter()
        try:
            result = respond(text, history=history, primary=primary,
                             voice_control=args.microphone or args.voice_commands, cloud_history=cloud_history,
                             progress=lambda event: emit(**event), log_transcript=not args.omit_transcript,
                             previous_reply=previous_reply)
        except LocalModelUnavailable as error:
            if not args.microphone:
                raise
            record_voice_route(route_text, {"source": "ollama", "status": "model_unavailable"})
            emit("model_unavailable", message=str(error))
            return MODEL_UNAVAILABLE_EXIT
        except (OSError, ValueError):
            if args.microphone:
                record_voice_route(route_text, {"status": "error"})
            raise
        if args.microphone and result.get("action"):
            diagnostics["turn_id"] = uuid4().hex
            diagnostics["playback"] = "pending" if args.play else "not_requested"
            if result["action"] == "stop_voice_session":
                diagnostics["playback"] = "not_requested"
                emit("voice_stopped", message=result["answer"])
                return 0
            record_voice_route(route_text, result, **diagnostics)
        emit("latency", phase="llm", ms=round((time.perf_counter() - started) * 1000))
        emit("answer", question=text, answer=result["answer"], provider=result["source"],
             fallback_reason=result.get("fallback_reason"), action=result.get("action"), status=result.get("status"),
             timer_seconds=result.get("timer_seconds"))
        started = time.perf_counter()
        try:
            if args.qwen_local:
                from qwen_local import synthesize as qwen_synthesize
                wav = qwen_synthesize(result["answer"])
            else:
                wav = synthesize(result["answer"], args.speed)
            with wave.open(BytesIO(wav), "rb") as source:
                rate, frames = source.getframerate(), source.getnframes()
                if source.getnchannels() != 1 or source.getsampwidth() != 2 or not frames:
                    raise ValueError("Piper не вернула пригодный голосовой сигнал.")
                pcm = source.readframes(frames)
                if len(pcm) != frames * 2:
                    raise ValueError("Piper вернула неполный голосовой сигнал.")
        except (OSError, ValueError, subprocess.SubprocessError, wave.Error, EOFError):
            if not (args.microphone and args.play):
                raise
            diagnostics["playback"] = "failed"
            engine = "Qwen3-TTS" if args.qwen_local else "Piper"
            emit("speech_unavailable", message=f"{engine} не озвучила ответ. Ответ доступен в HUD.")
            return SPEECH_UNAVAILABLE_EXIT
        emit("latency", phase="tts", ms=round((time.perf_counter() - started) * 1000))
        if args.output:
            args.output.write_bytes(wav)
        if args.play:
            emit("speaking")
            diagnostics["capture_to_playback_ms"] = round((time.perf_counter() - capture_end) * 1000)
            diagnostics["playback"] = "started"
            device, interrupted = playback(pcm, rate, args.output_device, args.volume,
                                           args.input_device if args.barge_in else None, expected=args.input_key)
            diagnostics.update(output_device=device, playback="interrupted" if interrupted else "done")
            emit("played", device=device)
            if interrupted:
                emit("interrupted", message="Ответ прерван. Повтори новую фразу после сигнала «Слушаю».")
                return 3
        emit("done", frames=frames, sample_rate=rate)
        return 0
    except NoSpeech as error:
        emit("no_speech", message=str(error))
        return 2
    except Exception as error:
        if diagnostics.get("playback") in ("pending", "started"):
            diagnostics["playback"] = "failed"
        message = str(error) if isinstance(error, ValueError) else (
            "Не удалось выполнить голосовой цикл. Проверьте аудиоустройство и локальные модели."
        )
        emit("error", message=message)
        return 1
    finally:
        if args.microphone and result is not None:
            record_voice_route(route_text, result, **diagnostics)


if __name__ == "__main__":
    sys.exit(main())
