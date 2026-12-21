"""Scheduled acceptance checks for local text features."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from assistant import respond
from dialogue import Dialogue


def supervisor(job):
    return "plan", "Verify read-only Windows info, an Ollama reply, and SQLite save, search and reset."


def developer(job):
    system = respond("/system")
    answer = respond("Сколько минут в одном часе? Ответь только цифрами.")["answer"]
    with TemporaryDirectory() as directory:
        path = Path(directory) / "dialogue.sqlite3"
        dialogue = Dialogue(path)
        revision, _ = dialogue.snapshot()
        stored = dialogue.save(revision, "Проверка памяти", "Контрольная реплика")
        restored = Dialogue(path).search("ПАМЯТИ")
        dialogue.clear()
        empty = not dialogue.snapshot()[1]
    return "draft", json.dumps({
        "system": system, "answer": answer,
        "memory": stored and len(restored) == 1 and empty,
    }, ensure_ascii=False)


def reviewer(job):
    evidence = json.loads(job["draft"])
    system = evidence["system"]
    if system["source"] != "windows" or system["data"]["build"] <= 0:
        return "revise", "The Windows command did not return a valid build."
    if evidence["answer"].strip().rstrip(".") != "60":
        return "revise", "The local model did not return the expected test answer."
    if not evidence["memory"]:
        return "revise", "SQLite write, reopen, search or reset failed."
    return "done", (
        "# Проверка текстового ядра JARVIS X\n\n"
        f"- Команда /system вернула сборку Windows {system['data']['build']}.\n"
        "- Локальная Ollama ответила «60» на контрольный вопрос.\n"
        "- SQLite сохранила тестовую реплику. Поиск нашёл её после повторного открытия. Очистка вернула пустой контекст.\n"
        "- Reviewer сверил результаты трёх проверок.\n"
    )
