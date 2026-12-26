# Architecture

## Runtime shape

J.A.R.V.I.S. X is a Windows-first assistant organized as cooperating Python modules. `jarvis.py` provides the local orchestration queue and `hud.py` hosts the PySide6 interface. The core text assistant can run without downloaded models; cloud and local inference are configured independently.

```text
HUD / CLI
   ├── text and voice input
   └── task orchestrator (SQLite)
          ├── request router (assistant.py, text_plan.py)
          │      ├── Gemini API (primary cloud provider)
          │      └── Ollama (local fallback)
          ├── guarded Windows tools (app/folder/file/audio modules)
          └── speech services (Whisper/Vosk → assistant → Piper)
```

## Responsibilities

- **Request routing:** `assistant.py` chooses the provider and tool route. `text_plan.py` validates multi-step plans and records outcomes.
- **Providers:** Gemini networking and local credential handling live in `gemini_network.py` and `gemini_credentials.py`. Ollama is reached through its local HTTP API.
- **Windows tools:** `app_tools.py`, `folder_tools.py`, `text_files.py`, `text_close.py`, and `text_audio.py` expose constrained operations. Inputs are parsed and checked before execution.
- **Persistence:** `jarvis.py`, `dialogue.py`, and plan modules store local state in SQLite under ignored `state/`.
- **Desktop interface:** `hud.py` connects QML in `hud.qml` to the assistant and system metrics.
- **Speech:** `voice_runtime.py` coordinates capture, recognition, response routing, and optional playback. Whisper/Vosk models and Piper voices are local installations and are not source dependencies checked into Git.

## Target hardware

JARVIS-X targets Windows with compatible audio drivers for voice features. GPU speech inference is optional; the application can use CPU paths when configured. Model size and GPU memory use are deployment choices documented alongside each model setup.

## Data boundaries

Source code and documentation are versioned. User prompts, database files, audio recordings, credentials, downloaded models, and runtime logs remain local. See [Security](SECURITY.md).
