"""Synthesize a short reply as a local WAV using the vetted Piper wheel."""
from io import BytesIO
import json
import os
from pathlib import Path, PureWindowsPath
import stat
import sys
import wave


ROOT = Path(__file__).resolve().parent
HOME = ROOT / "state" / "piper"


def reject_link(path):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return
    if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        raise ValueError("Linked Piper paths are not supported")


def local_path(value):
    relative = PureWindowsPath(value)
    if (not relative.parts or relative.anchor or ".." in relative.parts
            or any(c in value for c in ':*?"<>|')):
        raise ValueError("Expected a local path relative to state/piper")
    path = HOME
    for part in relative.parts:
        if part.endswith((" ", ".")) or PureWindowsPath(part).is_reserved():
            raise ValueError("Invalid Windows path component")
        path /= part
        reject_link(path)
    return path


def load_voice():
    reject_link(HOME.parent)
    reject_link(HOME)
    model_name = os.environ.get("JARVIS_PIPER_MODEL", "ru_RU-denis-medium.onnx")
    model = local_path(model_name)
    config = local_path(os.environ.get("JARVIS_PIPER_CONFIG", model_name + ".json"))
    if not model.is_file() or model.suffix.lower() != ".onnx" or config.suffix.lower() != ".json":
        raise ValueError("Expected a local ONNX voice and JSON configuration")
    if json.loads(config.read_text(encoding="utf-8")).get("phoneme_type", "espeak") != "espeak":
        raise ValueError("Only local eSpeak voices are supported")

    site = local_path("site")
    for name in ("piper_tts", "piper"):
        reject_link(site / name)
    sys.path.insert(0, str(site))
    try:
        import piper_tts as package
    except ModuleNotFoundError as error:
        if error.name != "piper_tts":
            raise
        import piper as package
        from piper.config import SynthesisConfig
    else:
        from piper_tts.config import SynthesisConfig

    data = (local_path(os.environ["JARVIS_PIPER_ESPEAK"]) if "JARVIS_PIPER_ESPEAK" in os.environ
            else Path(package.__file__).parent / "espeak-ng-data")
    reject_link(data)
    reject_link(data / "phondata")
    if not (data / "phondata").is_file():
        raise ValueError("Piper eSpeak data unavailable")
    voice = package.PiperVoice.load(str(model), config_path=str(config), espeak_data_dir=str(data))
    return voice, SynthesisConfig


if __name__ == "__main__":
    text = sys.stdin.buffer.read(8192).decode("utf-8").strip()
    voice, SynthesisConfig = load_voice()
    result = BytesIO()
    with wave.open(result, "wb") as target:
        speed = float(sys.argv[1]) if len(sys.argv) > 1 else 1.0
        noise = {"noise_scale": 0.0, "noise_w_scale": 0.0} if "--deterministic" in sys.argv[2:] else {}
        voice.synthesize_wav(text, target, syn_config=SynthesisConfig(length_scale=1 / speed, **noise))
    sys.stdout.buffer.write(result.getvalue())
