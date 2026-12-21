# Security

## Secrets and local data

- Never commit API keys, access tokens, passwords, private keys, `.env` files, or credential exports.
- Keep Gemini credentials in the Windows-protected local store or an ignored `.env` file.
- SQLite databases, journals, recordings, model files, and generated logs belong under ignored local state directories.
- `.env.example` contains names and empty values only.
- Review `git diff --cached` and run a secret scan before every push.

## Windows actions

Windows tools should remain allowlisted and validate paths, targets, and request arguments before invoking a process. Do not add arbitrary shell execution to model-facing tools. Keep destructive actions behind explicit checks and report what was actually performed.

## Reporting

Do not include credentials, full user paths, private prompts, or personal recordings in public issues. For a suspected secret in Git history, revoke it first, then coordinate history cleanup; deleting the current file alone does not remove earlier commits.
