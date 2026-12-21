"""One-shot Gemini connectivity check, scoped to a confirmed free profile."""
import json
from pathlib import Path
import re
from assistant import gemini_failure, gemini_provider
from gemini_credentials import private, profile_status, unlock


def is_confirmation(answer):
    return isinstance(answer, str) and re.fullmatch(r"ok\s*[.!?]*", answer.strip().casefold()) is not None


def supervisor(job):
    return "plan", "Verify one minimal Gemini request on a confirmed Free Tier project."


def developer(job):
    state = Path(job["queue_db"]).parent
    profile, reason = profile_status(state)
    if profile is None or job.get("roadmap", {}).get("id") != "live-gemini-" + profile["id"]:
        return "blocked", reason or "The approved profile changed before the probe."
    try:
        key = unlock(profile)
        claim = private(state) / f"probe-{profile['id']}.attempted"
        with claim.open("x", encoding="ascii") as marker:
            marker.write("Attempt reserved.\n")
    except FileExistsError:
        return "blocked", "The one-shot probe was already attempted for this profile."
    except (OSError, ValueError):
        return "blocked", "Could not safely unlock the credential or reserve the probe."
    try:
        reply = gemini_provider(profile["model"], api_key=key, max_output_tokens=16)
        answer = reply("Reply with exactly OK.", ())
    except (OSError, ValueError, TypeError, AttributeError) as error:
        return "blocked", f"Gemini probe failed: {gemini_failure(error)}. The probe will not retry."
    evidence = {
        "profile_id": profile["id"], "accepted": is_confirmation(answer),
        "model": profile["model"], "probe_requests": 1,
    }
    if profile.get("save_probe_answer") is True:
        evidence["answer"] = answer.replace(key, "[ключ скрыт]")
    return "draft", json.dumps(evidence, ensure_ascii=False)


def reviewer(job):
    try:
        evidence = json.loads(job["draft"])
    except (TypeError, ValueError):
        return "blocked", "No valid saved probe response."
    if not isinstance(evidence, dict) or "error" in evidence:
        return "blocked", "No valid saved probe response."
    profile, reason = profile_status(Path(job["queue_db"]).parent)
    if profile is None or profile["id"] != evidence.get("profile_id"):
        return "blocked", reason or "The profile changed before review."
    accepted = is_confirmation(evidence["answer"]) if "answer" in evidence else evidence.get("accepted") is True
    if (not accepted or type(evidence.get("probe_requests")) is not int or evidence["probe_requests"] != 1
            or evidence.get("model") != profile["model"]):
        return "blocked", "The single probe did not return the expected confirmation."
    return "done", json.dumps({**evidence, "accepted": True}, ensure_ascii=False)
