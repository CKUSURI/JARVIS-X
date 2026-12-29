"""One local GigaAM v4 utterance. See docs/gigaam.md for the model contract."""
from io import BytesIO
import json
from pathlib import Path
import sys
import wave


def validate_wav(source):
    if not source or len(source) > 6 * 1024 * 1024:
        raise ValueError
    try:
        with wave.open(BytesIO(source)) as wav:
            frames = wav.getnframes()
            if (wav.getnchannels() != 1 or wav.getsampwidth() != 2
                    or not 8000 <= wav.getframerate() <= 192000
                    or not frames or len(wav.readframes(frames)) != frames * 2):
                raise ValueError
            return frames / wav.getframerate()
    except (wave.Error, EOFError) as error:
        raise ValueError from error


def recognize(source, directory):
    if validate_wav(source) > 30:
        raise ValueError
    if not directory.is_absolute() or directory.drive.startswith("\\\\"):
        raise ValueError
    files = [directory / name for name in ("encoder.int8.onnx", "decoder.onnx", "joiner.onnx", "tokens.txt")]
    for path in [*reversed(directory.parents), directory, *files]:
        if path.is_symlink() or path.is_junction():
            raise ValueError
    if not all(path.is_file() for path in files):
        raise ValueError

    from whisper_probe import decode_pcm
    import sherpa_onnx

    samples = decode_pcm(source)
    encoder, decoder, joiner, tokens = map(str, files)
    recognizer = sherpa_onnx.OfflineRecognizer.from_transducer(
        encoder=encoder, decoder=decoder, joiner=joiner, tokens=tokens,
        model_type="nemo_transducer", feature_dim=64, sample_rate=16000,
        num_threads=2, provider="cpu",
    )
    stream = recognizer.create_stream()
    stream.accept_waveform(16000, samples)
    recognizer.decode_stream(stream)
    text = stream.result.text
    if not isinstance(text, str) or len(text) > 4096:
        raise ValueError
    return text.strip()


if __name__ == "__main__":
    try:
        print(json.dumps(recognize(sys.stdin.buffer.read(6 * 1024 * 1024 + 1), Path(sys.argv[1]))))
    except (Exception, SystemExit):
        sys.exit(1)
