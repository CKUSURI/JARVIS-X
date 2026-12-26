"""One local Qwen3-TTS Base turn. No model dependencies in the parent."""
from io import BytesIO
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import wave

RATE = 24000
MAX_OUTPUT = RATE * 45
OFFLINE = dict(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1",
               HF_HUB_DISABLE_TELEMETRY="1", HF_HUB_DISABLE_IMPLICIT_TOKEN="1")


def local(name):
    raw = os.environ.get("JARVIS_QWEN_" + name, "")
    path = Path(raw)
    if not path.is_absolute() or raw.replace("\\", "/").startswith("//") or ".." in path.parts:
        raise ValueError
    if os.name == "nt":
        import ctypes
        if ctypes.windll.kernel32.GetDriveTypeW(path.anchor) != 3 or ":" in raw[2:]:
            raise ValueError
    for part in (*reversed(path.parents), path):
        info = part.lstat()
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise ValueError
    return path


# Runtime files in the official unsharded 12 Hz Base 0.6B snapshot.
FILES = {
    "": {"config.json", "generation_config.json", "merges.txt", "model.safetensors",
         "preprocessor_config.json", "tokenizer_config.json", "vocab.json"},
    "speech_tokenizer": {"config.json", "configuration.json", "model.safetensors",
                         "preprocessor_config.json"},
}


def check_snapshot(root):
    for folder, required in FILES.items():
        directory = root / folder
        allowed = required | ({"speech_tokenizer", "README.md", ".gitattributes"} if not folder else set())
        found = set()
        for path in directory.iterdir():
            info = path.lstat()
            if path.name not in allowed or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                raise ValueError
            if path.name == "speech_tokenizer":
                if not stat.S_ISDIR(info.st_mode):
                    raise ValueError
            elif not stat.S_ISREG(info.st_mode) or not info.st_size:
                raise ValueError
            found.add(path.name)
        if not required <= found or (not folder and "speech_tokenizer" not in found):
            raise ValueError
    tokenizer = json.loads(read(root / "speech_tokenizer" / "config.json", 256 * 1024))
    if tokenizer.get("model_type") != "qwen3_tts_tokenizer_12hz":
        raise ValueError


def read(path, limit):
    if not path.is_file() or path.is_symlink():
        raise ValueError
    with path.open("rb") as stream:
        data = stream.read(limit + 1)
    if not data or len(data) > limit:
        raise ValueError
    return data


def pcm(data, seconds):
    if len(data) > RATE * seconds * 2 + 4096 or int.from_bytes(data[4:8], "little") != len(data)-8:
        raise ValueError
    with wave.open(BytesIO(data), "rb") as source:
        count = source.getnframes()
        if (source.getnchannels(), source.getsampwidth(), source.getframerate()) != (1, 2, RATE):
            raise ValueError
        if not 0 < count <= RATE * seconds:
            raise ValueError
        samples = source.readframes(count + 1)
        if len(samples) != count * 2:
            raise ValueError
        return samples


def render(text):
    if not text.strip() or len(text) > 400:
        raise ValueError
    model = local("MODEL")
    check_snapshot(model)
    cfg = json.loads(read(model / "config.json", 256 * 1024))
    if (cfg["model_type"], cfg["tts_model_type"], cfg["tts_model_size"]) != ("qwen3_tts", "base", "0b6"):
        raise ValueError
    ref = pcm(read(local("REFERENCE"), 600000), 12)
    transcript = read(local("TRANSCRIPT"), 2048).decode("utf-8").strip()
    if len(ref) < 2 * RATE * 3 or not transcript or len(transcript) > 400:
        raise ValueError

    import numpy as np
    from qwen_tts import Qwen3TTSModel

    engine = Qwen3TTSModel.from_pretrained(str(model), local_files_only=True,
                                           trust_remote_code=False, use_safetensors=True)
    audio = np.frombuffer(ref, dtype="<i2").astype(np.float32) / 32768
    waves, rate = engine.generate_voice_clone(text=text, language="Russian", ref_audio=(audio, RATE),
                                               ref_text=transcript, max_new_tokens=540)
    if rate != RATE or len(waves) != 1:
        raise ValueError
    samples = np.asarray(waves[0])
    if samples.ndim != 1 or not 0 < samples.size <= MAX_OUTPUT or not np.isfinite(samples).all():
        raise ValueError
    buf = BytesIO()
    with wave.open(buf, "wb") as out:
        out.setparams((1, 2, RATE, 0, "NONE", ""))
        out.writeframes((np.clip(samples, -1, 1) * 32767).astype("<i2").tobytes())
    return buf.getvalue()


def synthesize(text):
    try:
        if not text.strip() or len(text) > 400:
            raise ValueError
        python = local("PYTHON")
        if not python.is_file() or (os.name == "nt" and python.suffix.lower() != ".exe"):
            raise ValueError
        result = subprocess.run([str(python), "-I", "-B", str(Path(__file__).resolve())],
                                input=text.encode(), stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                timeout=120, env={**os.environ, **OFFLINE})
        if result.returncode:
            raise ValueError
        pcm(result.stdout, 45)
        return result.stdout
    except subprocess.TimeoutExpired:
        raise ValueError("Истекло время ожидания Qwen3-TTS.") from None
    except Exception:
        raise ValueError("Проверьте локальную модель, окружение и образец Qwen3-TTS.") from None


def offline(event, args):
    if event in ("socket.connect", "socket.getaddrinfo", "socket.sendto"):
        raise PermissionError


if __name__ == "__main__":
    try:
        os.environ.update(OFFLINE)
        sys.addaudithook(offline)
        with os.fdopen(os.dup(1), "wb") as output:
            os.dup2(2, 1)
            output.write(render(sys.stdin.buffer.read(1601).decode("utf-8")))
    except Exception:
        sys.exit(1)
