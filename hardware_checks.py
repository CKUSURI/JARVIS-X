"""Allowlisted hardware and QML acceptance checks for Supervisor."""
import json
import os
from pathlib import Path
import re
import subprocess

from folder_tools import ADDRESS


ROOT = Path(__file__).resolve().parent
KINDS = {"verify-hud", "verify-voice-fixture", "verify-mic", "verify-voice-pipeline", "verify-audio-output"}
PLANS = {
    "verify-hud": "Load QML offscreen and compare the rendered state with the read-only queue.",
    "verify-voice-fixture": "Recognize the bundled synthetic Russian WAV locally.",
    "verify-mic": "Probe only a G733 input for four seconds. Keep audio and transcript in memory.",
    "verify-voice-pipeline": "Run the synthetic WAV through Whisper, local Ollama and Piper, without playback.",
    "verify-audio-output": "Send one quiet 300 ms test tone through the selected Windows audio output.",
}


def supervisor(job):
    return "plan", PLANS[job["kind"]]


def developer(job):
    python = os.environ.get("JARVIS_HARDWARE_PYTHON")
    if not python or not Path(python).is_file():
        return "blocked", "Local PySide6/Vosk Python was not configured for the worker."
    kind = job["kind"]
    stage_id = job.get("roadmap", {}).get("id")
    hud_check = {"hud-voice-controls": "--check-voice",
                 "hud-voice-diagnostics-latency": "--check-voice",
                 "hud-text-input": "--check-text",
                 "hud-live-dialogue": "--check-dialogue",
                 "hud-vad-context": "--check-dialogue",
                 "hud-stt-replay": "--check-recording",
                 "hud-state-core": "--check-core",
                 "hud-layout-modes-r2": "--check-core",
                 "hud-diagnostics-panel": "--check-route-panel",
                 "hud-resource-metrics": "--check-core",
                 "hud-personalization": "--check-preferences",
                 "hud-gemini-free-tier-r2": "--check-free-tier"}.get(stage_id, "--check")
    if kind == "verify-hud":
        args = [str(ROOT / "hud.py"), hud_check, "--db", job["queue_db"]]
    elif kind == "verify-voice-pipeline":
        fixture = ROOT / "state" / "voice-fixture.wav"
        if not fixture.is_file():
            return "blocked", "A local state/voice-fixture.wav is required for this hardware check."
        args = [str(ROOT / "voice_runtime.py"), "--wav", str(fixture), "--local"]
        if stage_id == "voice-whisper-vad-speed":
            args += ["--speed", "1.15"]
    elif kind == "verify-audio-output":
        args = [str(ROOT / "audio_diagnostics.py"), "speakers"]
    else:
        if kind == "verify-voice-fixture" and not (ROOT / "state" / "voice-fixture.wav").is_file():
            return "blocked", "A local state/voice-fixture.wav is required for this hardware check."
        model = os.environ.get("JARVIS_VOSK_MODEL")
        if not model or not Path(model).is_dir():
            return "blocked", "Local Russian Vosk model was not configured for the worker."
        mode = "microphone" if kind == "verify-mic" else "fixture"
        args = [str(ROOT / "voice_probe.py"), mode, model]
    result = subprocess.run(
        [python, "-B", "-X", "utf8", *args], cwd=ROOT,
        timeout=30 if kind == "verify-voice-pipeline" or hud_check != "--check" else 22,
        capture_output=True, encoding="utf-8", creationflags=subprocess.CREATE_NO_WINDOW,
    )
    if result.returncode:
        if kind == "verify-audio-output":
            return "blocked", "Selected local output did not accept the test tone."
        if kind == "verify-voice-pipeline":
            raise RuntimeError("The fixed synthetic voice pipeline did not complete.")
        detail = result.stderr.strip().splitlines()
        raise RuntimeError(detail[-1] if detail else f"Local probe exited {result.returncode}.")
    if kind == "verify-voice-pipeline" or kind == "verify-audio-output":
        messages = list(map(json.loads, result.stdout.splitlines()))
        evidence = {message["event"]: message for message in messages}
        evidence["latencies"] = {message["phase"]: message["ms"] for message in messages
                                 if message["event"] == "latency"}
    else:
        evidence = json.loads(result.stdout)
    if stage_id == "hud-desktop-shortcut":
        receipt = Path(job["queue_db"]).parent / "launcher-check.json"
        if not receipt.is_file():
            return "blocked", "The desktop shortcut acceptance receipt is missing."
        evidence["launcher"] = json.loads(receipt.read_text(encoding="utf-8-sig"))
    if stage_id == "whisper-model-comparison":
        receipt = Path(job["queue_db"]).parent / "whisper-benchmark.jsonl"
        if not receipt.is_file():
            return "blocked", "Local Whisper benchmark receipt is missing."
        evidence["benchmark"] = [json.loads(line) for line in receipt.read_text(encoding="utf-8-sig").splitlines()]
    if stage_id == "whisper-cuda-comparison":
        receipt = Path(job["queue_db"]).parent / "whisper-gpu-benchmark.jsonl"
        if not receipt.is_file():
            return "blocked", "Local CUDA benchmark receipt is missing."
        evidence["gpu_benchmark"] = [json.loads(line) for line in receipt.read_text(encoding="utf-8-sig").splitlines()]
    if stage_id == "hud-layout-modes-r2":
        visual = Path(job["queue_db"]).parent / "hud-visual"
        receipt = visual / "review.json"
        if not receipt.is_file():
            return "blocked", "The Windows screenshot review is missing."
        evidence["visual_review"] = json.loads(receipt.read_text(encoding="utf-8"))
        frames = [(visual / name).read_bytes() for name in ("before.png", "compact.png", "expanded.png")]
        evidence["visual_frames"] = all(frame.startswith(b"\x89PNG\r\n\x1a\n") for frame in frames) and len(set(frames)) == 3
    if stage_id == "hud-resource-metrics":
        visual = Path(job["queue_db"]).parent / "hud-visual"
        evidence["metrics"] = json.loads((visual / "metrics-evidence.json").read_text(encoding="utf-8"))
        evidence["metrics_review"] = json.loads((visual / "metrics-review.json").read_text(encoding="utf-8"))
        evidence["metrics_images"] = all(
            (visual / f"metrics-{name}.png").read_bytes().startswith(b"\x89PNG\r\n\x1a\n")
            for name in ("compact", "expanded", "unavailable")
        )
    if stage_id == "windows-custom-folders":
        receipt = Path(job["queue_db"]).parent / "folder-alias-evidence.json"
        if not receipt.is_file():
            return "blocked", "The Windows folder alias acceptance receipt is missing."
        evidence["folder_aliases"] = json.loads(receipt.read_text(encoding="utf-8-sig"))
        run = subprocess.run([python, "-B", "-X", "utf8", "-m", "unittest", "-q",
                              "test_text_files", "test_text_plan", "test_app_tools"],
                             cwd=ROOT, timeout=15, capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW)
        evidence["folder_alias_tests"] = run.returncode == 0
    if stage_id == "text-plan-list":
        receipt = Path(job["queue_db"]).parent / "text-plan-list-evidence.json"
        evidence["plan_list"] = json.loads(receipt.read_text(encoding="utf-8-sig"))
        run = subprocess.run([python, "-B", "-X", "utf8", "-m", "unittest", "-q", "test_text_plan"],
                             cwd=ROOT, timeout=15, capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW)
        evidence["plan_list_tests"] = run.returncode == 0
    if stage_id == "text-plan-cancellation":
        receipt = Path(job["queue_db"]).parent / "text-plan-cancel-evidence.json"
        evidence["plan_cancel"] = json.loads(receipt.read_text(encoding="utf-8-sig"))
        run = subprocess.run([python, "-B", "-X", "utf8", "-m", "unittest", "-q",
                              "test_text_plan", "test_text_files", "test_text_audio", "test_text_close", "test_app_tools"],
                             cwd=ROOT, timeout=15, capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW)
        evidence["plan_cancel_tests"] = run.returncode == 0
    if stage_id == "text-move-recovery":
        receipt = Path(job["queue_db"]).parent / "text-move-recovery.json"
        evidence["move_recovery"] = json.loads(receipt.read_text(encoding="utf-8-sig"))
        run = subprocess.run([python, "-B", "-X", "utf8", "-m", "unittest", "-q",
                              "test_text_plan", "test_text_files", "test_text_audio", "test_text_close", "test_app_tools"],
                             cwd=ROOT, timeout=15, capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW)
        evidence["move_recovery_tests"] = run.returncode == 0
    if stage_id == "text-plan-resume":
        receipt = Path(job["queue_db"]).parent / "text-plan-resume-evidence.json"
        evidence["plan_resume"] = json.loads(receipt.read_text(encoding="utf-8-sig"))
        run = subprocess.run([python, "-B", "-X", "utf8", "-m", "unittest", "-q",
                              "test_text_plan", "test_text_files", "test_text_audio", "test_text_close", "test_app_tools"],
                             cwd=ROOT, timeout=15, capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW)
        evidence["plan_resume_tests"] = run.returncode == 0
    if stage_id == "text-copy-recovery":
        receipt = Path(job["queue_db"]).parent / "text-copy-recovery-evidence.json"
        evidence["copy_recovery"] = json.loads(receipt.read_text(encoding="utf-8-sig"))
        run = subprocess.run([python, "-B", "-X", "utf8", "-m", "unittest", "-q",
                              "test_text_plan", "test_text_files", "test_text_audio", "test_text_close", "test_app_tools"],
                             cwd=ROOT, timeout=15, capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW)
        evidence["copy_recovery_tests"] = run.returncode == 0
    if stage_id == "text-plan-inspection":
        receipt = Path(job["queue_db"]).parent / "text-plan-interruption.json"
        evidence["text_plan_interruption"] = json.loads(receipt.read_text(encoding="utf-8-sig"))
    if stage_id == "multi-step-tools-r2":
        receipt = Path(job["queue_db"]).parent / "text-plan-evidence.json"
        evidence["text_plan"] = json.loads(receipt.read_text(encoding="utf-8-sig"))
        run = subprocess.run([python, "-B", "-X", "utf8", "-m", "unittest", "-q",
                              "test_text_plan", "test_text_files", "test_text_audio", "test_text_close", "test_app_tools"],
                             cwd=ROOT, timeout=15, capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW)
        evidence["text_plan_tests"] = run.returncode == 0
    if stage_id == "windows-text-files":
        receipt = Path(job["queue_db"]).parent / "text-files-evidence.json"
        evidence["text_files"] = json.loads(receipt.read_text(encoding="utf-8-sig"))
        run = subprocess.run([python, "-B", "-X", "utf8", "-m", "unittest", "-q", "test_text_files"],
                             cwd=ROOT, timeout=15, capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW)
        evidence["text_files_tests"] = run.returncode == 0
    if stage_id == "windows-system-audio":
        root = Path(job["queue_db"]).parent
        evidence["text_media"] = json.loads((root / "text-media-evidence.json").read_text(encoding="utf-8-sig"))
        evidence["text_output"] = json.loads((root / "text-output-evidence.json").read_text(encoding="utf-8-sig"))
    if stage_id == "windows-audio-endpoint":
        receipt = Path(job["queue_db"]).parent / "text-audio-evidence.json"
        evidence["text_audio"] = json.loads(receipt.read_text(encoding="utf-8-sig"))
        run = subprocess.run([python, "-B", "-X", "utf8", "-m", "unittest", "-q", "test_text_audio"],
                             cwd=ROOT, timeout=15, capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW)
        evidence["text_audio_tests"] = run.returncode == 0
    if stage_id == "windows-close-app-r2":
        root = Path(job["queue_db"]).parent
        evidence["calculator"] = json.loads((root / "calculator-text-final.json").read_text(encoding="utf-8-sig"))
        run = subprocess.run([python, "-B", "-X", "utf8", "-m", "unittest", "-q", "test_text_close", "test_app_tools"],
                             cwd=ROOT, timeout=15, capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW)
        evidence["text_close_tests"] = run.returncode == 0
    if stage_id in ("windows-launch-apps-r2", "windows-basic-window-controls"):
        filename = "windows-app-evidence.json" if stage_id == "windows-launch-apps-r2" else "windows-window-evidence.json"
        receipt = Path(job["queue_db"]).parent / filename
        evidence["windows_app"] = json.loads(receipt.read_text(encoding="utf-8-sig"))
        run = subprocess.run([python, "-B", "-X", "utf8", "-m", "unittest", "-q", "test_app_tools"],
                             cwd=ROOT, timeout=15, capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW)
        evidence["windows_app_tests"] = run.returncode == 0
    if stage_id == "open-folder-tool":
        receipt = Path(job["queue_db"]).parent / "folder-tool-check.json"
        if not receipt.is_file():
            return "blocked", "Local Explorer verification receipt is missing."
        evidence["folder_tool"] = json.loads(receipt.read_text(encoding="utf-8-sig"))
    if stage_id == "open-folder-hud-routing":
        trace = Path(job["queue_db"]).parent / "voice-routing.jsonl"
        if not trace.is_file():
            return "blocked", "No live HUD voice route was recorded."
        routes = set()
        for line in trace.read_text(encoding="utf-8").splitlines():
            route = json.loads(line)["route"]
            phrase = route["recognized"].casefold().rstrip(".!?")
            spoken = ADDRESS.sub("", phrase, count=1)
            if (spoken in ("открой папку с фотографиями", "открой папу с фотографиями")
                    and route["tool"] == "open_folder"
                    and route["result"] == "ok" and route["provider"] == "windows"
                    and route["fallback_reason"] is None):
                routes.add("with_name" if spoken != phrase else "without_name")
        evidence["folder_live"] = sorted(routes)
        check = subprocess.run(
            [python, "-B", "-X", "utf8", "-m", "unittest", "-q",
             "test_folder_tools", "test_voice_runtime.VoiceRuntimeTests."
             "test_microphone_dialogue_routes_folder_command_and_records_verified_outcome"],
            cwd=ROOT, timeout=15, capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW,
        )
        evidence["folder_regression"] = check.returncode == 0
    if stage_id in ("g733-audio-rates", "g733-wasapi-callback"):
        check = subprocess.run(
            [python, "-B", "-X", "utf8", "-c",
             "import json, unittest; "
             "suite=unittest.defaultTestLoader.loadTestsFromName('test_audio_rates'); "
             "run=unittest.TextTestRunner().run(suite); "
             "print(json.dumps({'passed': run.wasSuccessful(), 'tests': run.testsRun, "
             "'skipped': len(run.skipped)}))"],
            cwd=ROOT, timeout=15, capture_output=True, encoding="utf-8",
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        check.check_returncode()
        evidence["audio_rates"] = json.loads(check.stdout)
    return "draft", json.dumps(evidence, ensure_ascii=False)


def reviewer(job):
    evidence = json.loads(job["draft"])
    kind = job["kind"]
    if kind == "verify-mic":
        if evidence.get("status") == "WAITING_FOR_DEVICE":
            return "waiting_device", evidence["reason"]
        if evidence.get("status") != "SPEECH" or not evidence.get("words") or evidence.get("peak", 0) < 250:
            return "revise", "G733 evidence has no recognized speech signal."
        return "done", (
            "# Проверка микрофона Logitech G733\n\n"
            f"Получен сигнал, распознано слов: {evidence['words']}. Аудио и текст не сохранялись.\n"
        )
    if kind == "verify-voice-fixture":
        expected = "для чего нужен микрофон"
        if evidence.get("text", "").casefold().strip() != expected:
            return "revise", "The Russian fixture was not recognized as expected."
        return "done", f"# Проверка записи Vosk\n\nСовпала контрольная фраза «{expected}».\n"
    if kind == "verify-voice-pipeline":
        answer = evidence.get("answer", {})
        done = evidence.get("done", {})
        phrase = re.sub(r"[^а-яё ]", "", answer.get("question", "").casefold()).strip()
        if (phrase != "для чего нужен микрофон" or answer.get("provider") != "ollama"
                or not answer.get("answer") or done.get("frames", 0) <= 0):
            return "revise", "The pipeline did not produce the expected Whisper, Ollama and Piper evidence."
        if job.get("roadmap", {}).get("id") == "voice-whisper-vad-speed" and not {"recognizing", "thinking"} <= evidence.keys():
            return "revise", "Missing recognition and model phases."
        timings = evidence.get("latencies", {})
        timing_keys = ("stt", "llm", "tts")
        if job.get("roadmap", {}).get("id") == "voice-stage-latencies" and any(
            not isinstance(timings.get(key), int) or timings[key] <= 0 for key in timing_keys
        ):
            return "revise", "Expected separate positive STT, model and TTS times."
        return "done", (
            "# Проверка Whisper → Ollama → Piper\n\n"
            "Whisper распознал контрольную фразу. Ollama вернула ответ локально. "
            f"Piper создала моно PCM16: {done['frames']} отсчётов при {done['sample_rate']} Гц. "
            "Микрофон и воспроизведение не включались.\n"
            + (f"Один прогон: STT {timings['stt']} мс · LLM {timings['llm']} мс · TTS {timings['tts']} мс.\n"
               if all(key in timings for key in timing_keys) else "")
        )
    if kind == "verify-audio-output":
        device = evidence.get("speaker_checked", {}).get("device")
        if not device:
            return "blocked", "Output completion was not observed."
        return "done", (
            "# Проверка выбранного выхода\n\n"
            f"Драйвер завершил воспроизведение тихого тестового сигнала на устройстве «{device}». "
            "Слышимость в наушниках не проверялась наблюдателем.\n"
        )
    if evidence.get("qml") is not True or not evidence.get("phase") or not isinstance(evidence.get("completed"), int):
        return "revise", "The QML display did not show the current queue state."
    if job.get("roadmap", {}).get("id") == "windows-custom-folders":
        rows = [(row.get("action"), row.get("status")) for row in evidence.get("folder_aliases", [])]
        if (evidence.get("folder_alias_tests") is not True or rows != [
                ("create_folder", "ok"), ("create_file", "ok"), ("register_folder", "ok"),
                ("find_file", "ok"), ("open_folder", "ok"), ("register_folder", "conflict"), ("list_folders", "ok")]):
            return "revise", "Expected verified Windows folder opening, scoped search and blocked alias replacement."
        return "done", (
            "# Пользовательские папки Windows\n\n"
            "На Windows сохранён псевдоним тестовой папки Загрузок. В отдельном процессе найдены файл и сама папка, "
            "открытие подтверждено Проводником. Дублирование имени отклонено. Тесты проверили отказ от системного пути "
            "и папки, заменённой после регистрации.\n"
        )
    if job.get("roadmap", {}).get("id") == "text-plan-list":
        proof = evidence.get("plan_list", {})
        if (evidence.get("plan_list_tests") is not True or proof.get("plans", 0) <= 0
                or proof.get("sorted") is not True or proof.get("read_only") is not True):
            return "revise", "Expected verified read-only listing from the live plan journal."
        return "done", (
            "# Список текстовых планов Windows\n\n"
            "Обе команды прочитали рабочую SQLite. Планы отсортированы от новых к старым, "
            "контрольная сумма базы сохранилась. Фильтр отдельно проверен на журнале с ожидающим планом.\n"
        )
    if job.get("roadmap", {}).get("id") == "text-plan-cancellation":
        rows = evidence.get("plan_cancel", [])
        if (evidence.get("plan_cancel_tests") is not True
                or [(r["restored"], r["steps"]) for r in rows] != [
                    (True, ["ok", "cancelled"]), (False, ["unconfirmed", "cancelled"])]
                or not all(r["next_absent"] is True and r["copy_preserved"] is True for r in rows)):
            return "revise", "Expected cancellation without altering a confirmed or interrupted file operation."
        return "done", (
            "# Отмена оставшихся шагов текстового плана\n\n"
            "На Windows проверена отмена восстановленного и прерванного планов. "
            "Созданная копия осталась на месте. Ожидающий шаг не запускался. "
            "Неподтверждённый результат сохранился в журнале. Повторное продолжение отклонено.\n"
        )
    if job.get("roadmap", {}).get("id") == "text-move-recovery":
        rows = evidence.get("move_recovery", [])
        if (evidence.get("move_recovery_tests") is not True
                or [(r["recreated"], r["recovery"], r["resume"], r["next_executed"]) for r in rows] != [
                    (False, "awaiting_next", "ok", True), (True, "needs_review", "blocked", False)]
                or not all(r["inode_unchanged"] is True for r in rows)):
            return "revise", "Expected verified move recovery and refusal when source reappears."
        return "done", (
            "# Восстановление после перемещения файла\n\n"
            "На Windows процесс аварийно завершён после перемещения и до записи результата. "
            "Новый процесс подтвердил назначение, исходный путь отсутствовал. "
            "После явного продолжения выполнен только следующий шаг. "
            "Появление файла по исходному пути заблокировало продолжение.\n"
        )
    if job.get("roadmap", {}).get("id") == "text-plan-resume":
        rows = evidence.get("plan_resume", [])
        if (evidence.get("plan_resume_tests") is not True
                or [(r["stale"], r["resume"], r["next_executed"]) for r in rows] != [
                    (False, "ok", True), (True, "needs_review", False)]
                or not all(r["duplicate"] == "blocked" and r["copy_replayed"] is False for r in rows)):
            return "revise", "Expected explicit resume, stale-copy refusal and rejected replay."
        return "done", (
            "# Продолжение восстановленного текстового плана\n\n"
            "На Windows отдельный процесс продолжил план по номеру после восстановления. "
            "Выполнен только оставшийся шаг. Повторный запуск отклонён. "
            "Если копия изменилась после восстановления, оставшийся шаг заблокирован.\n"
        )
    if job.get("roadmap", {}).get("id") == "text-copy-recovery":
        cases = evidence.get("copy_recovery", [])
        if (evidence.get("copy_recovery_tests") is not True
                or [(row["replaced"], row["status"]) for row in cases] != [(False, "awaiting_next"), (True, "needs_review")]
                or not all(row["no_replay"] is True and row["exit_code"] == 17 for row in cases)):
            return "revise", "Expected verified copy, replaced-file refusal and no replay after process exit."
        return "done", (
            "# Восстановление плана после копирования\n\n"
            "На Windows тестовый процесс завершён после создания копии и до записи результата шага. "
            "Новый процесс сверил SHA-256 и идентификатор файла. Следующий шаг остался в очереди. "
            "Подменённый файл с теми же байтами потребовал ручной проверки.\n"
        )
    if job.get("roadmap", {}).get("id") == "text-plan-inspection":
        proof = evidence.get("text_plan_interruption", {})
        if proof.get("exit_code") != 17 or proof.get("stored") != ["ok", "running"] or proof.get("no_replay") is not True:
            return "revise", "Expected a terminated process and a readable plan without re-execution."
        return "done", (
            "# История прерванного текстового плана\n\n"
            "Тестовый процесс завершён перед вторым действием. Новый процесс прочитал SQLite. "
            "Первый файл существовал, второй не создавался. Команда чтения истории не повторила шаги.\n"
        )
    if job.get("roadmap", {}).get("id") == "multi-step-tools-r2":
        proof = evidence.get("text_plan", {})
        cases = proof.get("scenarios", [])
        if (evidence.get("text_plan_tests") is not True
                or not all(proof.get(key) is True for key in ("hud_progress", "hud_log"))
                or [row["status"] for row in cases] != ["ok", "partial", "blocked"]
                or cases[1]["steps"] != [["open_file", "missing"], ["create_file", "skipped"]]
                or cases[2]["steps"] != [["create_file", "skipped"], ["launch_app", "blocked"]]):
            return "revise", "Expected successful plan, dependency stop, preflight refusal and visible HUD journal."
        return "done", (
            "# Многошаговые текстовые команды Windows\n\n"
            "В реальном HUD проверены успешный план, остановка после ошибки и отказ до начала действий. "
            "Ход и результаты появлялись в журнале. Проверены сохранённые записи SQLite и тестовые файлы.\n"
        )
    if job.get("roadmap", {}).get("id") == "windows-text-files":
        expected = [("create_folder", "ok"), ("create_file", "ok"), ("find_file", "ok"),
                    ("copy_file", "ok"), ("copy_file", "conflict"), ("move_file", "ok"), ("open_file", "ok")]
        rows = [(row.get("action"), row.get("status")) for row in evidence.get("text_files", [])
                if row.get("source") == "windows"]
        if rows != expected or evidence.get("text_files_tests") is not True:
            return "revise", "Expected verified real filesystem operations and rejection of an existing destination."
        return "done", (
            "# Текстовое управление файлами Windows\n\n"
            "В отдельной папке Загрузок подтверждены создание папки и файла, поиск, копирование и перемещение, "
            "отказ при совпадении имени и открытие уникального тестового файла в Блокноте. "
            "Отдельные тесты проверили содержимое копии, опасные пути и блокировку удаления и перезаписи.\n"
        )
    if job.get("roadmap", {}).get("id") == "windows-system-audio":
        media = evidence.get("text_media", [])
        output = evidence.get("text_output", {})
        expected = ("«пауза»", "«воспроизведение»", "Track 2", "Track 1")
        if (len(media) != len(expected) or not all(
                row.get("status") == "ok" and row.get("action") == "media_session" and label in row.get("answer", "")
                for row, label in zip(media, expected))
                or output.get("restored") is not True or len(output.get("verified", ())) != 2):
            return "revise", "Expected verified transport changes and restored output after two real switches."
        return "done", (
            "# Текстовое управление медиасессией и выходом Windows\n\n"
            "В собственной медиасессии Windows подтверждены пауза, возобновление и переход между двумя тестовыми треками. "
            "Выход мультимедиа переключён между Realtek и NVIDIA Broadcast с подтверждением Windows. "
            "Исходное устройство восстановлено.\n"
        )
    if job.get("roadmap", {}).get("id") == "windows-audio-endpoint":
        proof = evidence.get("text_audio", {})
        if (evidence.get("text_audio_tests") is not True or "Realtek" not in proof.get("device", "")
                or not all(proof.get(key) is True for key in ("volume", "mute", "unmute", "restored", "default_untouched"))):
            return "revise", "Expected verified volume and mute on a real endpoint, restoration and text-routing tests."
        return "done", (
            "# Текстовое управление громкостью Windows\n\n"
            "На выходе Realtek прочитаны обратно изменённая громкость, отключение и включение звука. "
            "Исходное состояние восстановлено. Устройство по умолчанию не менялось. "
            "Проверка смены устройства и управление активной медиасессией вынесены в следующий этап.\n"
        )
    if job.get("roadmap", {}).get("id") == "windows-close-app-r2":
        rows = evidence.get("calculator", [])
        close = [row["status"] for row in rows if row["action"] == "close_app"]
        windows = {row["action"] for row in rows if row["status"] == "ok" and row["action"] != "close_app"}
        if (evidence.get("text_close_tests") is not True or close != ["confirmation_required", "ok", "blocked"]
                or windows != {"minimize_app", "maximize_app", "restore_app", "switch_app"}):
            return "revise", "Expected text confirmation, native close request and real Calculator results."
        return "done", (
            "# Текстовое управление и закрытие окна\n\n"
            "На настоящем окне Калькулятора подтверждены сворачивание, разворачивание, восстановление и фокус. "
            "Отдельный запрос на закрытие подтверждён один раз. Повторный запрос с тем же подтверждением отклонён. "
            "Windows подтвердила закрытие окна. Автоматические сценарии проверили срок действия подтверждения "
            "и его привязку к окну.\n"
        )
    if job.get("roadmap", {}).get("id") == "windows-basic-window-controls":
        rows = evidence.get("windows_app", [])
        if (evidence.get("windows_app_tests") is not True
                or {row["action"] for row in rows if row["source"] == "windows" and row["status"] == "ok"}
                != {"minimize_app", "maximize_app", "restore_app", "switch_app"}):
            return "revise", "Expected four verified operations on a real Windows window."
        return "done", (
            "# Базовое управление окнами Windows\n\n"
            "Windows подтвердила сворачивание, разворачивание, восстановление и фокус окна Блокнота. "
            "Проверка использовала локальные текстовые команды.\n"
        )
    if job.get("roadmap", {}).get("id") == "windows-launch-apps-r2":
        receipt = evidence.get("windows_app", {})
        result = receipt.get("answer", {})
        lookup = receipt.get("lookup", {})
        if (evidence.get("windows_app_tests") is not True or result.get("action") != "launch_app"
                or result.get("provider") != "windows" or result.get("status") != "ok"
                or lookup.get("action") != "find_app" or lookup.get("status") != "ok"
                or not receipt.get("whisper_input", {}).get("frames") or not receipt.get("done", {}).get("frames")):
            return "revise", "Expected live Windows search and confirmed launch from a WAV plus all app tool regressions."
        return "done", (
            "# Поиск и запуск приложений Windows\n\n"
            "Whisper распознал синтетическую команду, Windows подтвердила запуск Блокнота, "
            "Piper сформировала ответ. Поиск использовал меню «Пуск». Вызов языковой модели заблокирован в проверке. "
            "Живой микрофон не использовался.\n"
        )
    if job.get("roadmap", {}).get("id") == "hud-stt-replay" and evidence.get("recording_controls") is not True:
        return "revise", "Opt-in recording, selected output, or clearing the replay buffer failed."
    if job.get("roadmap", {}).get("id") == "hud-state-core":
        if evidence.get("voice_core") is not True:
            return "revise", "The HUD core did not follow voice states, level or window visibility."
        return "done", (
            "# Ядро HUD 2.0\n\n"
            "QML отобразил ожидание, прослушивание, обработку, ответ и ошибку. "
            "Размер центра менялся с уровнем микрофона; при скрытии окна вращение останавливалось. "
            "События поданы тестом, микрофон не открыт.\n"
        )
    if job.get("roadmap", {}).get("id") == "hud-layout-modes-r2":
        visual = evidence.get("visual_review", {})
        if (evidence.get("voice_core") is not True or evidence.get("visual_frames") is not True
                or visual.get("accepted") is not True or not visual.get("observations")):
            return "revise", "Expected both layouts, three distinct screenshots and a visual review."
        return "done", "# Визуальная проверка HUD 2.0\n\n" + visual["observations"] + "\n"
    if job.get("roadmap", {}).get("id") == "hud-diagnostics-panel":
        if evidence.get("route_panel") is not True:
            return "revise", "The expanded HUD could not switch to the voice route log."
        return "done", (
            "# Диагностика и журнал команд HUD\n\n"
            "В расширенном режиме проверено переключение на журнал. Контрольная запись видна, "
            "повреждённая строка пропущена. Аудио не открывалось.\n"
        )
    if job.get("roadmap", {}).get("id") == "hud-resource-metrics":
        measured = evidence.get("metrics", {})
        sample, oracle = measured.get("sample", {}), measured.get("nvidia", {})
        visual = evidence.get("metrics_review", {})
        if (not evidence.get("metrics_images") or visual.get("accepted") is not True
                or not all(measured.get(key) is True for key in ("compact_paused", "hidden_paused", "unavailable_handled"))
                or any(sample.get(key) is None for key in ("cpu", "gpu", "ram_used", "disk_free", "vram_total"))
                or sample["vram_total"] != oracle.get("vram_total")):
            return "revise", "Expected reviewed Windows screenshots and verified live metrics."
        cpu = measured["expanded_cpu_percent"] - measured["compact_cpu_percent"]
        ram = measured["expanded_ram_mib"] - measured["compact_ram_mib"]
        return "done", (
            "# Системный мониторинг HUD\n\n"
            f"{visual['observations']}\n\n"
            f"Разница между режимами в коротком замере процесса HUD составила {cpu:+.2f} п.п. CPU "
            f"и {ram:+.1f} МиБ рабочего набора. Общий объём VRAM совпал с отдельным замером NVIDIA.\n"
        )
    if job.get("roadmap", {}).get("id") == "hud-personalization":
        if evidence.get("preferences") is not True:
            return "revise", "The HUD did not restore its mode, animation setting and sampling frequency."
        return "done", "# Настройки HUD\n\nСохранение режима окна, интервала опроса и отключения анимации проверено.\n"
    if job.get("roadmap", {}).get("id") == "open-folder-tool":
        receipt = evidence.get("folder_tool", {})
        answer = receipt.get("answer", {})
        if (answer.get("action") != "open_folder" or answer.get("provider") != "windows"
                or answer.get("status") != "ok" or "Изображения" not in answer.get("answer", "")
                or receipt.get("whisper_input", {}).get("frames", 0) <= 0
                or receipt.get("done", {}).get("frames", 0) <= 0):
            return "revise", "Expected Whisper input, confirmed Explorer navigation and a spoken result."
        return "done", (
            "# Проверка открытия папки голосом\n\n"
            "Whisper распознал синтетическую команду, локальный инструмент подтвердил папку "
            "«Изображения» в Проводнике, Piper сформировал голосовой ответ.\n"
        )
    if job.get("roadmap", {}).get("id") == "open-folder-hud-routing":
        routes = evidence.get("folder_live", [])
        if not routes or evidence.get("folder_regression") is not True:
            return "revise", "Expected a confirmed live route and regression tests for both variants."
        forms = "с обращением и без него" if len(routes) == 2 else (
            "с обращением" if "with_name" in routes else "без обращения"
        )
        return "done", (
            "# Проверка маршрутизации голосовых команд HUD\n\n"
            f"Живой журнал подтвердил локальный инструмент и открытие Изображений {forms}. "
            "Регрессионные тесты проверили обе формулировки и отсутствие перехода к модели.\n"
        )
    if job.get("roadmap", {}).get("id") in ("g733-audio-rates", "g733-wasapi-callback"):
        rates = evidence.get("audio_rates", {})
        if not rates.get("passed") or rates.get("tests") != 3 or rates.get("skipped") != 0:
            return "revise", "The sample-rate, duration and pitch tests must run without skips."
        return "done", (
            "# Проверка частот аудиотракта\n\n"
            "Whisper получил 16 000 отсчётов из секунды аудио 48 кГц. "
            "Одна секунда и тон 440 Гц сохранены при выводе 48 → 48, 16 → 48 и 48 → 44,1 кГц. "
            "Пакеты WASAPI объединены без изменения отсчётов. "
            "Проверка с синтетическим сигналом без открытия реального устройства.\n"
        )
    if job.get("roadmap", {}).get("id") == "whisper-cuda-comparison":
        runs = {run["model"]: run for run in evidence.get("gpu_benchmark", []) if run.get("device") == "cuda"}
        if set(runs) != {"faster-whisper-small", "faster-whisper-medium"} or any(
            run.get("error") or run.get("vram_samples", 0) < 2 or run.get("vram_peak_mib", 0) <= 0
            for run in runs.values()
        ):
            return "revise", "Both CUDA models must complete with measured VRAM."
        cases = []
        for run in runs.values():
            rows = run["rows"]
            cases.append([(row["pass"], row["variant"], row["expected"]) for row in rows])
            if (len(rows) != 21 or len(set(cases[-1])) != 21
                    or sum(row["variant"] == "g733" and row["actual"] is None for row in rows) != 3
                    or any(row["ms"] <= 0 or row["errors"] < 0 for row in rows)):
                return "revise", "Expected three passes on the same fixtures, including private G733 audio."
        if cases[0] != cases[1]:
            return "revise", "CUDA model inputs did not match."
        return "done", "# Сравнение Whisper на RTX 4060\n\n" + "\n".join(
            f"- {model}: {sum(row['errors'] for row in run['rows'] if row['pass'] == 1)} ошибок "
            f"в первом проходе, пик VRAM {run['vram_peak_mib']} МиБ."
            for model, run in runs.items()
        ) + "\n"
    if job.get("roadmap", {}).get("id") == "whisper-model-comparison":
        benchmark = evidence.get("benchmark", [])
        cpu = {run["model"]: run["rows"] for run in benchmark if run["device"] == "cpu"}
        if set(cpu) != {"faster-whisper-small", "faster-whisper-medium"}:
            return "revise", "Expected both local CPU models in the receipt."
        sets = [{(row["expected"], row["variant"]) for row in rows} for rows in cpu.values()]
        if (sets[0] != sets[1] or len(sets[0]) != 6
                or any(len(rows) != 6 or any(row["ms"] <= 0 or row["words"] <= 0
                                            or row["errors"] < 0 for row in rows) for rows in cpu.values())
                or not any(run["device"] == "cuda" for run in benchmark)):
            return "revise", "Expected identical Russian test cases, error counts, timings, and a CUDA result."
        return "done", "# Сравнение Whisper\n\n" + "\n".join(
            f"- {model}: {sum(row['errors'] for row in rows)} ошибок на "
            f"{sum(row['words'] for row in rows)} слов, {sum(row['ms'] for row in rows) / len(rows):.0f} мс."
            for model, rows in cpu.items()
        ) + "\n"
    if job.get("roadmap", {}).get("id") == "hud-voice-controls" and (
        evidence.get("controls") is not True or evidence.get("voice_states") is not True
        or evidence.get("voice_fixture") is not True
    ):
        return "revise", "The HUD did not render the microphone controls and voice status."
    if job.get("roadmap", {}).get("id") == "hud-audio-diagnostics" and evidence.get("audio_controls") is not True:
        return "revise", "The microphone meter and audio test controls did not render."
    if job.get("roadmap", {}).get("id") == "hud-device-placement" and (
        evidence.get("placement") is not True or evidence.get("device_selection") is not True
    ):
        return "revise", "HUD placement or audio device selection did not match expectations."
    if job.get("roadmap", {}).get("id") == "hud-text-input" and evidence.get("text_fixture") is not True:
        return "revise", "The QML text input did not receive a verified local reply."
    if job.get("roadmap", {}).get("id") in ("hud-live-dialogue", "hud-vad-context") and evidence.get("dialogue_controls") is not True:
        return "revise", "Dialogue controls did not verify manual start, delayed resume and device removal."
    if job.get("roadmap", {}).get("id") == "hud-gemini-free-tier-r2" and evidence.get("free_tier_controls") is not True:
        return "revise", "The Free Tier banner, fallback and confirmation dialog were not verified."
    if job.get("roadmap", {}).get("id") == "hud-voice-diagnostics-latency" and evidence.get("diagnostic_ui") is not True:
        return "revise", "The diagnostic controls or rendered timing labels were missing."
    launcher = evidence.get("launcher", {})
    if job.get("roadmap", {}).get("id") == "hud-desktop-shortcut" and (
        launcher.get("bridge") != "pythonw"
        or Path(launcher.get("shortcut", "")).name != "JARVIS X.lnk"
        or not Path(launcher.get("shortcut", "")).is_file()
        or any(launcher.get(flag) is not True for flag in (
            "hud_opened", "same_instance", "closed_cleanly", "ollama_ready", "worker_running", "hidden_shell"))
    ):
        return "revise", "The desktop shortcut evidence did not verify launch, single instance and clean exit."
    return "done", (
        "# Проверка HUD\n\n"
        f"PySide6 загрузила QML вне экрана. Отображённое состояние совпало с SQLite: {evidence['phase']}. "
        f"Завершённых заданий на момент проверки: {evidence['completed']}.\n"
        + ("HUD запустил голосовой процесс на тестовом WAV и отобразил Ollama и историю команды.\n"
           if evidence.get("voice_fixture") else "")
        + ("Проверены кнопки ввода и вывода и реакция шкалы на имитацию уровня.\n"
           if evidence.get("audio_controls") else "")
        + ("Проверены центрирование, возврат из-за границ экрана и выбор устройств без записи.\n"
           if evidence.get("placement") and evidence.get("device_selection") else "")
        + ("Кнопка «Отправить» передала русский вопрос локальной Ollama. "
           "Ответ «60» и команда появились в HUD. Аудиоустройство не открывалось.\n"
           if evidence.get("text_fixture") else "")
        + ("На имитации проверены ручной запуск, пауза после ответа и отключение при исчезновении G733.\n"
           if evidence.get("dialogue_controls") else "")
        + ("Проверены текст последней фразы, разрешение на хранение в памяти, передача записи выбранному выходу и очистка.\n"
           if evidence.get("recording_controls") else "")
        + ("На локальной имитации проверены предупреждение об истечении Free Tier, причина перехода на Ollama "
           "и открытие диалога ручного продления без изменения тарифа.\n"
           if evidence.get("free_tier_controls") else "")
        + ("HUD показал отдельные замеры от реального локального прогона и доступные шаги диагностики.\n"
           if evidence.get("diagnostic_ui") else "")
        + ("Проверен настоящий ярлык рабочего стола: оболочка скрыта, повторный запуск оставил тот же HUD, "
           "закрытие прошло штатно, Ollama и рабочий процесс остались доступны.\n"
           if launcher else "")
    )
