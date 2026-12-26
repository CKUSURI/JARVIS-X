# J.A.R.V.I.S. X

J.A.R.V.I.S. X is a Windows personal assistant and local task orchestrator. It combines Gemini for cloud responses, Ollama as a local fallback, a PySide6 desktop HUD, SQLite-backed task and dialogue state, and guarded Windows tools. Voice features use Whisper-compatible speech recognition and Piper TTS when the optional local runtimes and models are installed.

This repository contains the existing Windows prototype. The code is organized as focused Python modules; model weights, voice samples, credentials, runtime state, and databases stay on the local machine.

## Architecture

- `assistant.py`, `dialogue.py`, and `text_plan.py` route text requests, maintain conversation state, and supervise plans.
- `gemini_credentials.py`, `gemini_network.py`, and `gemini_check.py` manage explicit Gemini configuration and network access. `assistant.py` can fall back to Ollama.
- `app_tools.py`, `folder_tools.py`, `text_files.py`, `text_audio.py`, and `text_close.py` implement allowlisted Windows actions with validation.
- `jarvis.py`, `roadmap.py`, and `hardware_checks.py` manage the local SQLite task queue and optional hardware checks.
- `hud.py`, `hud.qml`, and `system_metrics.py` provide the PySide6 desktop interface.
- `voice_runtime.py`, `voice_activity.py`, `voice_probe.py`, and `whisper_probe.py` contain speech input, routing, and diagnostics. Voice dependencies and model files are optional and installed separately.
- `docs/` describes architecture, roadmap, development, and security practices.

JARVIS-X targets Windows with compatible audio drivers for voice features. CPU-only use is possible for the base assistant; local speech model speed depends on installed runtimes and weights.

## Requirements

- Windows 10/11
- Python 3.12 (64-bit)
- Ollama for local model fallback
- Gemini API access for cloud responses
- Optional: local speech models and runtimes for Whisper/Vosk and Piper

## Local setup

In PowerShell, from the repository directory:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

Copy `.env.example` to `.env` only if you use the environment-based configuration in your local integrations. Put real credentials in `.env` or the Windows-protected local credential store; never commit them.

Check the orchestrator:

```powershell
python -X utf8 jarvis.py status
python -X utf8 jarvis.py health
```

Run the desktop HUD with `python hud.py`. For the full optional speech stack, see [Development](docs/DEVELOPMENT.md). No model weights or audio fixtures are included in this repository.

## Checks

```powershell
python -m unittest discover -v
python -m compileall -q .
```

GitHub Actions runs these checks on Windows with Python 3.12.

## Documentation

- [Architecture](docs/ARCHITECTURE.md)
- [Roadmap](docs/ROADMAP.md)
- [Security](docs/SECURITY.md)
- [Development](docs/DEVELOPMENT.md)

[Опциональная озвучка ElevenLabs для CLI: передача текста и расход квоты](docs/ELEVENLABS.ru.md)
