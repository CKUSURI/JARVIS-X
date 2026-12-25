"""Text entry point for the JARVIS X assistant."""
import argparse
from datetime import datetime
from decimal import Decimal, Inexact, localcontext
import json
import os
import operator
from pathlib import Path
import platform
import re
import socket
import sqlite3
import ssl
import sys
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener
from urllib.error import HTTPError, URLError

from dialogue import Dialogue
from folder_tools import ADDRESS, supervise_folder
from app_tools import supervise_app
from text_close import CloseSession, close_from_text
from text_audio import audio_from_text
from text_files import files_from_text, open_saved_folder_from_text, voice_file_from_text
from text_plan import cancel_plan, inspect_plan, list_plans, recover_plan, resume_plan, run_plan
from gemini_credentials import STATE, approved_profile, unlock
from local_metrics import status_summary


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class FreeTierUnavailable(ValueError):
    pass


class LocalModelUnavailable(ValueError):
    pass


SYSTEM_PROMPT = "Ты JARVIS X. Отвечай кратко по-русски. Ты не выполняешь системные действия."
SYSTEM_COMMANDS = ("/system", "/система")
HELP_COMMANDS = ("/help", "что ты умеешь", "какие команды доступны", "покажи команды")
TIME_COMMANDS = {"который час", "сколько сейчас времени", "скажи время"}
DATE_COMMANDS = {"какое сегодня число", "какая сегодня дата", "какой сегодня день"}
MONTHS = ("января", "февраля", "марта", "апреля", "мая", "июня", "июля", "августа", "сентября",
          "октября", "ноября", "декабря")
WEEKDAYS = ("понедельник", "вторник", "среда", "четверг", "пятница", "суббота", "воскресенье")
TIMER_UNITS = {"секунд": 1, "минут": 60, "час": 3600}
TIMER_NUMBERS = {word: number for number, word in enumerate(
    ("один", "два", "три", "четыре", "пять", "шесть", "семь", "восемь", "девять", "десять"), 1
)} | {"одну": 1, "две": 2}


def timer_from_phrase(phrase):
    base = {"source": "windows", "action": "timer"}
    if phrase == "отмени таймер":
        return {**base, "status": "ok", "timer_seconds": 0, "answer": "Таймер отменён."}
    if not phrase.startswith(("поставь таймер", "установи таймер")):
        return None
    duration = re.fullmatch(r"(?:поставь|установи) таймер на ([0-9]{1,5}|[а-яё]+) (секунд|минут|час)(?:у|а|ы|ов)?", phrase)
    seconds = 0
    if duration:
        count = int(duration[1]) if duration[1].isdigit() else TIMER_NUMBERS.get(duration[1], 0)
        seconds = count * TIMER_UNITS[duration[2]]
    if not 1 <= seconds <= 86400:
        return {**base, "status": "clarify", "answer": "Укажите от одной секунды до 24 часов. Например, поставь таймер на 5 минут."}
    return {**base, "status": "ok", "timer_seconds": seconds, "answer": f"Таймер на {duration[1]} {phrase.split()[-1]}."}


ARITHMETIC = {
    "+": operator.add, "плюс": operator.add,
    "-": operator.sub, "минус": operator.sub,
    "*": operator.mul, "умножить на": operator.mul,
    "/": operator.truediv, "разделить на": operator.truediv,
}
OPERAND = r"(?:минус )?-?[0-9]{1,9}(?:[.,][0-9]{1,4})?"
ARITHMETIC_PATTERN = re.compile(
    rf"(?:посчитай|сколько будет) ({OPERAND})\s*({'|'.join(map(re.escape, ARITHMETIC))})\s*({OPERAND})"
)


def calculate_from_phrase(phrase):
    match = ARITHMETIC_PATTERN.fullmatch(phrase)
    if not match or any(value.startswith("минус -") for value in (match[1], match[3])):
        return None
    left, right = (Decimal(value.replace("минус ", "-").replace(",", ".")) for value in (match[1], match[3]))
    operation = ARITHMETIC[match[2]]
    base = {"source": "windows", "action": "calculate"}
    if operation is operator.truediv and not right:
        return {**base, "status": "clarify", "answer": "На ноль делить нельзя."}
    with localcontext() as context:
        context.prec = 26
        value = format(operation(left, right), "f")
        approximate = context.flags[Inexact]
    if "." in value:
        value = value.rstrip("0").rstrip(".")
    answer = "Примерно " if approximate else "Результат "
    return {**base, "status": "ok", "answer": answer + value.replace(".", ",") + "."}


def command_help(*, voice_control, text_control):
    examples = ["Открой Калькулятор", "Открой папку Документы", "Покажи состояние системы", "Который час?"]
    if voice_control:
        examples += ["Найди файл отчёт в папке Проект", "Пауза", "Выключи микрофон"]
    elif text_control:
        examples += ["Какая громкость?", "Установи громкость 35%", 'Найди файл "отчёт" в "Документы"',
                     "Открой Калькулятор, затем открой папку Документы", "Покажи последние планы"]
    return "Попробуйте эти команды.\n" + "\n".join(f"• {command}" for command in examples)


def post_json(url, body, timeout, headers=None):
    request = Request(
        url,
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json", **(headers or {})},
    )
    proxy = ProxyHandler() if url.startswith("https://") else ProxyHandler({})
    try:
        with build_opener(proxy, NoRedirect()).open(request, timeout=timeout) as response:
            result = json.loads(response.read(65536))
    except HTTPError as error:
        error.close()
        raise
    if not isinstance(result, dict):
        raise ValueError("Неверный формат ответа модели.")
    return result


def gemini_failure(error):
    if isinstance(error, FreeTierUnavailable):
        return "free_tier_unavailable"
    if isinstance(error, HTTPError):
        if error.code == 401:
            return "authorization_401"
        if error.code == 403:
            return "access_denied_403"
        return f"http_{error.code}"
    failure = error.reason if isinstance(error, URLError) else error
    for kind, label in ((TimeoutError, "timeout"), (socket.gaierror, "dns"),
                        (ssl.SSLError, "tls"), (json.JSONDecodeError, "invalid_json"),
                        (OSError, "network")):
        if isinstance(failure, kind):
            return label
    return "invalid_response"


def ollama_reply(text, history=()):
    body = {
        "model": "qwen2.5:3b",
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            *history,
            {"role": "user", "content": text},
        ],
        "stream": False,
        "options": {"num_gpu": 0, "num_predict": 192},
    }
    try:
        result = post_json("http://127.0.0.1:11434/api/chat", body, 60)
    except (OSError, ValueError) as error:
        raise LocalModelUnavailable("Ollama не ответила. Локальные команды Windows доступны.") from error
    message = result.get("message")
    answer = str(message.get("content") or "").strip() if isinstance(message, dict) else ""
    if result.get("done") is not True or not answer:
        raise LocalModelUnavailable("Ollama не вернула полный ответ. Локальные команды Windows доступны.")
    return answer


def gemini_provider(model, api_key=None, max_output_tokens=256):
    if not re.fullmatch(r"gemini-[a-zA-Z0-9._-]+", model):
        raise ValueError("Укажите имя модели Gemini, например имя из Google AI Studio.")
    api_key = api_key or os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key:
        raise ValueError("Для облачного режима нужна переменная GEMINI_API_KEY.")

    def reply(text, history):
        body = {
            "systemInstruction": {"parts": [{"text": SYSTEM_PROMPT}]},
            "contents": [
                {"role": "model" if item["role"] == "assistant" else "user",
                 "parts": [{"text": item["content"]}]}
                for item in (*history, {"role": "user", "content": text})
            ],
            "generationConfig": {"maxOutputTokens": max_output_tokens},
        }
        result = post_json(
            f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
            body, 15, {"x-goog-api-key": api_key},
        )
        try:
            candidate = result["candidates"][0]
            if candidate.get("finishReason") != "STOP":
                raise ValueError("Gemini не вернула полный ответ.")
            parts = candidate["content"]["parts"]
            answer = "".join(part.get("text", "") for part in parts if not part.get("thought")).strip()
        except (KeyError, IndexError, TypeError, AttributeError):
            raise ValueError("Неверная структура ответа Gemini.") from None
        if not answer:
            raise ValueError("Gemini вернула пустой ответ.")
        return answer

    return reply


def system_info():
    version = sys.getwindowsversion()
    return {
        "os": "Windows",
        "build": version.build,
        "architecture": platform.machine(),
        "logical_processors": os.cpu_count(),
    }


def respond(text, history=None, primary=None, dialogue=None, *, text_control=False, voice_control=False,
            cloud_history=None, progress=None, log_transcript=True, previous_reply="", close_context=None):
    text = text.strip()
    if not text or len(text) > 1500:
        raise ValueError("Введите от 1 до 1500 символов.")
    if text.casefold() in SYSTEM_COMMANDS:
        try:
            data = system_info()
        except OSError:
            if dialogue is not None:
                dialogue.record_action("system_info", "error")
            raise
        if dialogue is not None:
            dialogue.record_action("system_info", "ok")
        return {"source": "windows", "action": "system_info", "data": data}
    phrase = ADDRESS.sub("", " ".join(text.casefold().rstrip(".!?").split()), count=1)
    if phrase == "/help" or ((voice_control or text_control) and phrase in HELP_COMMANDS):
        return {"source": "windows", "action": "command_help", "status": "ok",
                "answer": command_help(voice_control=voice_control, text_control=text_control)}
    if text.startswith("/"):
        raise ValueError("Доступные команды: /help и /system.")
    tool_result = (
        (list_plans(text) or inspect_plan(text) or cancel_plan(text, progress) or recover_plan(text)
         or resume_plan(text, progress) or run_plan(text, progress) or close_from_text(text, close_context)
         or audio_from_text(text) or files_from_text(text))
        if text_control else None
    )
    if voice_control and not text_control:
        if phrase in ("повтори ответ", "повтори последний ответ"):
            tool_result = {"source": "windows", "action": "repeat_reply", "status": "ok" if previous_reply else "missing",
                           "answer": previous_reply or "В этом голосовом диалоге пока нет ответа для повтора."}
        elif phrase in ("заверши голосовой диалог", "останови голосовой диалог", "выключи микрофон"):
            tool_result = {"source": "windows", "action": "stop_voice_session", "status": "ok",
                           "answer": "Голосовой диалог завершён. Микрофон выключен."}
        elif phrase in ("начни новый диалог", "сбрось контекст диалога", "забудь контекст диалога"):
            if history is not None:
                history.clear()
            tool_result = {"source": "windows", "action": "reset_voice_context", "status": "ok",
                           "answer": "Начинаю новый диалог. Контекст этого сеанса сброшен."}
        else:
            tool_result = (run_plan(text, progress, voice=True, log_transcript=log_transcript)
                           or audio_from_text(text, allow_settings=False)
                           or voice_file_from_text(text))
    if tool_result is None and (phrase in TIME_COMMANDS or phrase in DATE_COMMANDS):
        now = datetime.now()
        answer = (f"Сейчас {now:%H:%M}." if phrase in TIME_COMMANDS
                  else f"Сегодня {WEEKDAYS[now.weekday()]}, {now.day} {MONTHS[now.month - 1]} {now.year} года.")
        tool_result = {"source": "windows", "action": "local_clock", "status": "ok", "answer": answer}
    if tool_result is None and (text_control or voice_control):
        tool_result = timer_from_phrase(phrase) or calculate_from_phrase(phrase)
    if tool_result is None and phrase in ("состояние системы", "покажи состояние системы", "как загружен компьютер"):
        summary = status_summary()
        tool_result = {"source": "windows", "action": "system_status", "status": "ok" if summary else "unavailable",
                       "answer": summary or "Метрики Windows сейчас недоступны."}
    tool_result = tool_result or supervise_app(text) or open_saved_folder_from_text(text) or supervise_folder(text)
    if tool_result is not None:
        if dialogue is not None:
            dialogue.record_action(tool_result["action"], tool_result["status"])
        return tool_result
    context = history or ()
    result = {"source": "ollama"}
    if primary is None:
        answer = ollama_reply(text, context)
    else:
        try:
            answer = primary(text, (cloud_history or ()) if voice_control else context)
            result["source"] = "gemini"
        except (OSError, ValueError) as error:
            reason = gemini_failure(error)
            if isinstance(error, HTTPError) and not error.closed:
                error.close()
            answer = ollama_reply(text, context)
            result["fallback_from"] = "gemini"
            result["fallback_reason"] = reason
    if history is not None:
        history.extend((
            {"role": "user", "content": text},
            {"role": "assistant", "content": answer[:1500]},
        ))
        del history[:-12]
    return {**result, "answer": answer}


def chat(primary=None, dialogue=None):
    history = []
    close_session = CloseSession()
    interactive = sys.stdin.isatty()
    while True:
        try:
            text = input("Ты> " if interactive else "")
        except (EOFError, KeyboardInterrupt):
            return
        if text.strip().casefold() == "/exit":
            return
        try:
            if text.strip().casefold() == "/reset":
                if dialogue is not None:
                    dialogue.clear()
                close_session = CloseSession()
                history.clear()
                print("Контекст очищен.", flush=True)
                continue
            command, *arguments = text.strip().casefold().split(maxsplit=1) or [""]
            if command in ("/find", "/actions"):
                if dialogue is None:
                    raise ValueError("Эта команда доступна в режиме --chat --remember.")
                if command == "/find":
                    if not arguments or len(arguments[0]) > 200:
                        raise ValueError("Введите запрос от 1 до 200 символов после /find.")
                    entries = dialogue.search(arguments[0])
                else:
                    if arguments:
                        raise ValueError("Команда /actions не принимает аргументы.")
                    entries = dialogue.actions()
                print(json.dumps(entries, ensure_ascii=False), flush=True)
                continue
            if dialogue is not None:
                revision, history = dialogue.snapshot()
            if command == "/history" and not arguments:
                print(json.dumps(history, ensure_ascii=False), flush=True)
                continue
            result = respond(text, history, primary, dialogue, text_control=True,
                             close_context=close_session.context(text))
            if dialogue is not None and result["source"] in ("ollama", "gemini"):
                if not dialogue.save(revision, history[-2]["content"], history[-1]["content"]):
                    print("История изменилась в другом сеансе. Ответ не сохранён.", file=sys.stderr)
            print(json.dumps(result, ensure_ascii=False), flush=True)
        except (OSError, ValueError, sqlite3.Error) as error:
            print(f"JARVIS X: {error}", file=sys.stderr, flush=True)


def default_primary(model=None):
    profile = approved_profile(STATE)
    if model and (profile is None or model != profile["model"]):
        raise ValueError("Для этой модели нет проверенного профиля Free Tier.")
    if profile is None:
        return None

    def primary(text, history):
        current = approved_profile(STATE)
        if current is None or current["id"] != profile["id"]:
            raise FreeTierUnavailable("Подтверждение бесплатного профиля Gemini истекло или изменилось.")
        return gemini_provider(current["model"], api_key=unlock(current))(text, history)

    return primary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("text", nargs="?", help="Вопрос или команда /system")
    parser.add_argument("--chat", action="store_true", help="Диалог с общим контекстом")
    parser.add_argument("--stdin", action="store_true", help="Прочитать один вопрос из стандартного ввода")
    parser.add_argument("--remember", action="store_true", help="Сохранять диалог в локальный SQLite")
    parser.add_argument("--gemini", metavar="MODEL", help="Разрешить отправку текста и контекста в Gemini")
    parser.add_argument("--local", action="store_true", help="Использовать только локальную Ollama")
    parser.add_argument("--hud-context", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.hud_context and not args.stdin:
        parser.error("--hud-context требует --stdin.")
    close_context = None
    if args.stdin:
        if args.text is not None or args.chat:
            parser.error("--stdin используется только для одного вопроса.")
        if args.hud_context:
            header = sys.stdin.readline(67)
            if not re.fullmatch(r"[0-9a-f]{32}:[0-9a-f]{32}\n", header):
                parser.error("Недопустимый контекст HUD.")
            close_context = header.rstrip()
        args.text = sys.stdin.read(1501)
        if len(args.text) > 1500:
            parser.error("Вопрос превышает лимит в 1500 символов.")
    if args.remember and (not args.chat or args.gemini):
        parser.error("--remember поддерживается только в локальном режиме --chat.")
    if args.local and args.gemini:
        parser.error("--local и --gemini несовместимы.")
    try:
        primary = None if args.local or args.remember else default_primary(args.gemini)
    except ValueError as error:
        parser.error(str(error))
    if args.chat and args.text is None:
        try:
            dialogue = Dialogue(Path(__file__).resolve().parent / "state" / "dialogue.sqlite3") if args.remember else None
            chat(primary, dialogue)
        except (OSError, sqlite3.Error) as error:
            parser.exit(1, f"JARVIS X: {error}\n")
        return
    if args.text is None or args.chat:
        parser.error("Укажите один вопрос или --chat.")
    try:
        def publish(event):
            print(json.dumps(event, ensure_ascii=False), flush=True)

        publish(respond(args.text, primary=primary, text_control=True, progress=publish,
                        close_context=close_context))
    except (OSError, ValueError) as error:
        parser.exit(1, f"JARVIS X: {error}\n")


if __name__ == "__main__":
    main()
