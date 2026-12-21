"""Synthesize a short reply as a local WAV using the vetted Piper wheel."""
from io import BytesIO
import os
from pathlib import Path
import sys
import wave


ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "state" / "piper" / "site"))
from piper import PiperVoice
from piper.config import SynthesisConfig


if __name__ == "__main__":
    text = sys.stdin.buffer.read(8192).decode("utf-8").strip()
    model = ROOT / "state" / "piper" / "ru_RU-denis-medium.onnx"
    os.chdir(ROOT / "state" / "piper" / "site" / "piper")
    voice = PiperVoice.load(str(model), espeak_data_dir="espeak-ng-data")
    result = BytesIO()
    with wave.open(result, "wb") as target:
        speed = float(sys.argv[1]) if len(sys.argv) > 1 else 1.0
        noise = {"noise_scale": 0.0, "noise_w_scale": 0.0} if "--deterministic" in sys.argv[2:] else {}
        voice.synthesize_wav(text, target, syn_config=SynthesisConfig(length_scale=1 / speed, **noise))
    sys.stdout.buffer.write(result.getvalue())
