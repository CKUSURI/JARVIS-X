# Roadmap

The repository is an existing prototype with text routing, guarded Windows actions, a SQLite-backed local queue, a PySide6 HUD, Gemini/Ollama provider paths, and optional speech support.

## Current foundation

- Keep the base install reproducible on Python 3.12.
- Keep secrets, databases, recordings, model weights, and local state outside Git.
- Run Windows unit tests and Python compilation checks in GitHub Actions.
- Keep routing, provider access, persistence, speech, UI, and Windows tools in separate modules.

## Next development areas

1. Make provider configuration and fallback status clear in the HUD.
2. Keep the task router independently testable and expand its explicit routing rules.
3. Improve SQLite migrations, backup handling, and recovery documentation.
4. Add opt-in speech setup with model checksum and local storage guidance.
5. Add focused tests for safe tool boundaries and failure recovery.
6. Document packaging and startup behavior for a clean Windows installation.

Changes should remain incremental. Downloaded models and user-specific test data belong in ignored local directories.
