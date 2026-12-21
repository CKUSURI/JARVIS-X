# Development

## Environment

Use 64-bit Python 3.12 on Windows. Create a virtual environment and install the base UI dependency:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements-dev.txt
```

The base application uses Python's standard library for the queue, provider HTTP calls, and local persistence. `requirements.txt` adds the PySide6 desktop interface. `requirements-voice.txt` adds optional speech libraries. Whisper/Vosk weights and Piper voice files must be downloaded separately into ignored local storage.

Optional recognition and benchmark checks use a WAV that you provide at `state/voice-fixture.wav`. The sample is ignored by Git and is not included in this repository.

## Run and inspect

```powershell
python -X utf8 jarvis.py status
python -X utf8 jarvis.py health
python hud.py
```

## Verify changes

```powershell
python -m compileall -q .
python -m unittest discover -v
```

The same checks run in `.github/workflows/python-checks.yml` on Windows with Python 3.12. Tests should use temporary directories and mocks; do not add real credentials, databases, recorded speech, or downloaded model artifacts to fixtures.

## Configuration

Use `.env.example` as a key-name reference. Keep actual keys in local environment variables, ignored `.env`, or the Windows-protected credential store. Start Ollama separately if local inference is needed.
