"""Read-only PySide6/QML dashboard for the local queue."""
import argparse
import base64
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import sys
import time

from PySide6.QtCore import QEventLoop, QLockFile, QMetaObject, QObject, Property, QProcess, QSettings, QSize, Qt, QTimer, QUrl, Signal, Slot
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlApplicationEngine, QQmlExpression
from PySide6.QtQuickControls2 import QQuickStyle
from system_metrics import SystemMetrics
from hud_ocr import OcrPanel
from hud_mcp import WindowHints
from text_close import CloseSession, close_command
from gemini_credentials import confirmation_status, renew_confirmation
from hud_placement import intersection, place
from voice_runtime import MODEL_UNAVAILABLE_EXIT, SPEECH_UNAVAILABLE_EXIT, silent_wav


ROOT = Path(__file__).resolve().parent
VOICE_STATES = {
    "listening": "Слушаю",
    "processing": "Обрабатываю",
    "recognizing": "Распознаю",
    "thinking": "Думаю",
    "answer": "Готовлю ответ",
    "speaking": "Говорю",
    "done": "Готов к новой команде",
}
FALLBACK_NAMES = {
    "timeout": "Gemini не ответила вовремя",
    "dns": "не удалось определить адрес Gemini",
    "tls": "не удалось установить защищённое соединение с Gemini",
    "network": "Gemini недоступна по сети",
    "authorization_401": "Gemini отклонила авторизацию",
    "access_denied_403": "Gemini отказала в доступе",
    "http_429": "Gemini сообщила о лимите запросов",
    "free_tier_unavailable": "Free Tier истёк или профиль изменился",
    "invalid_json": "Gemini вернула некорректный ответ",
    "invalid_response": "ответ Gemini не прошёл проверку",
}


def screen_rect(screen):
    rect = screen.availableGeometry()
    return rect.x(), rect.y(), rect.width(), rect.height()


def load_hud_preferences(window, settings):
    window.setProperty("expanded", settings.value("view/expanded", False, type=bool))
    window.setProperty("animationsEnabled", settings.value("view/animationsEnabled", True, type=bool))
    window.setProperty("logVoiceTranscript", settings.value("privacy/logVoiceTranscript", True, type=bool))
    try:
        interval = int(settings.value("view/metricIntervalIndex", 1))
    except (ValueError, TypeError):
        interval = 1
    window.setProperty("metricIntervalIndex", interval if interval in range(4) else 1)


def save_hud_preferences(window, settings):
    for name in ("expanded", "animationsEnabled", "metricIntervalIndex"):
        settings.setValue("view/" + name, window.property(name))
    settings.setValue("privacy/logVoiceTranscript", window.property("logVoiceTranscript"))
    settings.sync()


class Placement(QObject):
    def __init__(self, app, window, settings=None):
        super().__init__(window)
        self.app, self.window, self.settings = app, window, settings
        self.minimum = window.minimumSize()
        self.save_timer = QTimer(self)
        self.save_timer.setSingleShot(True)
        self.save_timer.setInterval(350)
        self.save_timer.timeout.connect(self.save)
        saved = None
        if settings is not None and settings.contains("position/x") and settings.contains("position/y"):
            try:
                saved = (int(settings.value("position/x")), int(settings.value("position/y")))
            except (TypeError, ValueError):
                pass
        self.set_visible(saved)
        for signal in (window.xChanged, window.yChanged, window.widthChanged, window.heightChanged):
            signal.connect(lambda *_: self.save_timer.start())
        for screen in app.screens():
            self.attach_screen(screen)
        app.screenAdded.connect(self.attach_screen)
        app.screenRemoved.connect(self.request_fit)
        app.primaryScreenChanged.connect(self.request_fit)
        app.aboutToQuit.connect(self.save)

    def attach_screen(self, screen):
        screen.availableGeometryChanged.connect(self.request_fit)

    def request_fit(self, *_):
        QTimer.singleShot(0, self.ensure_visible)

    def ensure_visible(self):
        self.set_visible((self.window.x(), self.window.y()))

    def set_visible(self, saved):
        primary = self.app.primaryScreen()
        if primary is None:
            return
        window = self.window
        x, y, width, height = place(saved, (window.width(), window.height()),
                                   [screen_rect(screen) for screen in self.app.screens()], screen_rect(primary))
        window.setMinimumSize(QSize(min(self.minimum.width(), width), min(self.minimum.height(), height)))
        if (window.width(), window.height()) != (width, height):
            window.resize(width, height)
        if (window.x(), window.y()) != (x, y):
            window.setPosition(x, y)

    def save(self):
        if self.settings is None:
            return
        window = self.window
        rect = (window.x(), window.y(), window.width(), window.height())
        if any(intersection(rect, screen_rect(screen)) == rect[2] * rect[3] for screen in self.app.screens()):
            self.settings.setValue("position/x", rect[0])
            self.settings.setValue("position/y", rect[1])
            self.settings.sync()


class Dashboard(QObject):
    changed = Signal()
    timerChanged = Signal()
    timerExpired = Signal()
    planChanged = Signal()

    def __init__(self, database, local_text=False, *, mcp_host=None):
        super().__init__()
        self.database = database
        self._ocr = OcrPanel(self)
        self._hints = WindowHints(self, mcp_host)
        self.close_session = CloseSession()
        self.local_text = local_text
        self.snapshot = ("Нет данных", 0, 0, "")
        self.voice_state = "Микрофон выключен"
        self.voice_stage = "idle"
        self.free_tier = confirmation_status(database.parent)
        self.provider_name = ""
        self.fallback = ""
        self.commands = []
        self.last_answer = ""
        self.replayable_answer = ""
        self.transcript_text = ""
        self.last_recording = b""
        self.keep_recording = False
        self.log_transcript = True
        self.audio_metrics = {}
        self.timings = {}
        self.permission_text = "Разрешения микрофона не проверены"
        self.voice_history = []
        self.voice_cloud_history = []
        self.previous_voice_reply = ""
        self.voice_payload = None
        self.voice_options = (1.0, 0.65, False, False)
        self.level = 0.0
        self.output_devices = [("Автоматически", None)]
        self.input_devices = [("Автоматически", None)]
        self.output_index = 0
        self.input_index = 0
        self.input_keys = [None]
        self.closing = False
        self.headset_present = None
        self.headset_required = False
        self.device_status = "Проверка списка аудиоустройств"
        self.scan_pending = False
        self.capturing = False
        self.scan = QProcess(self)
        self.scan_timeout = QTimer(self, singleShot=True)
        self.scan_timeout.timeout.connect(self.scan.kill)
        self.scan.finished.connect(self.read_devices)
        self.scan.errorOccurred.connect(self.scan_error)
        self.output_buffer = b""
        self.text_turn = None
        self.listening_session = False
        self.unsuccessful_turns = 0
        self.resume_timer = QTimer(self)
        self.resume_timer.setSingleShot(True)
        self.resume_timer.timeout.connect(self.next_voice_turn)
        self.command_timer = QTimer(self, singleShot=True, timerType=Qt.TimerType.PreciseTimer)
        self.command_timer.timeout.connect(self.timer_expired)
        self.timer_status = ""
        self.timer_settings = None
        self.voice = QProcess(self)
        self.voice.setWorkingDirectory(str(ROOT))
        self.voice.started.connect(self.send_text)
        self.voice.readyReadStandardOutput.connect(self.read_voice)
        self.voice.readyReadStandardError.connect(self.voice.readAllStandardError)
        self.voice.finished.connect(self.voice_finished)
        self.voice.errorOccurred.connect(self.voice_error)
        self.cancelled = False
        self.refresh()

    @Property(str, notify=changed)
    def phase(self):
        return self.snapshot[0]

    @Property(int, notify=changed)
    def queued(self):
        return self.snapshot[1]

    @Property(int, notify=changed)
    def completed(self):
        return self.snapshot[2]

    @Property(str, notify=changed)
    def roles(self):
        return "  ·  ".join(
            name.title() + (" работает" if self.snapshot[3] == name else " ждёт")
            for name in ("supervisor", "developer", "reviewer")
        )

    @Property(str, notify=changed)
    def voiceState(self):
        return self.voice_state

    @Property(str, notify=changed)
    def voiceStage(self):
        return self.voice_stage

    @Property(str, notify=changed)
    def provider(self):
        return self.provider_name or self.primaryProvider

    @Property(str, notify=changed)
    def primaryProvider(self):
        return self.free_tier[0]

    @Property(str, notify=changed)
    def freeStatus(self):
        return self.free_tier[1]

    @Property(bool, notify=changed)
    def canRenew(self):
        return self.free_tier[2]

    @Property(bool, notify=changed)
    def freeWarning(self):
        return self.free_tier[3]

    @Property(str, notify=changed)
    def fallbackStatus(self):
        return self.fallback

    @Slot()
    def confirmFreeTier(self):
        if self.local_text:
            return
        try:
            renew_confirmation(self.database.parent, attested=True)
        except (OSError, ValueError):
            self.voice_state = "Не удалось продлить профиль. Повтори проверку тарифа."
            self.changed.emit()
            return
        self.refresh()

    @Property("QStringList", notify=changed)
    def history(self):
        return self.commands

    @Slot(result="QVariantList")
    def recentVoiceRoutes(self):
        labels = {"ok": "Выполнено", "clarify": "Нужно уточнить", "error": "Ошибка",
                  "unavailable": "Недоступно", "unconfirmed": "Нет подтверждения",
                  "blocked": "Нет разрешения", "skipped": "Пропущено", "missing": "Не найдено",
                  "running": "Выполняется", "queued": "Ожидает", "conflict": "Конфликт",
                  "cancelled": "Отменено", "partial": "План остановлен на ошибке",
                  "model_unavailable": "Модель недоступна", "needs_review": "Нужна ручная проверка",
                  "already_running": "Уже запущено"}
        rows = []
        plans = self.database.parent / "text-plans.sqlite3"
        try:
            with closing(sqlite3.connect(plans.as_uri() + "?mode=ro", uri=True, timeout=0.03)) as db:
                for plan, number, command, action, status, detail, plan_state in db.execute(
                    """SELECT s.plan,s.number,s.command,s.action,s.status,s.detail,p.status FROM steps AS s
                       JOIN plans AS p ON p.id=s.plan ORDER BY s.plan DESC, s.number ASC LIMIT 12"""
                ):
                    route = detail or action
                    if number == 1 and plan_state in ("partial", "needs_review"):
                        route = f"{labels[plan_state]} · {route}"
                    rows.append({"command": f"{plan}.{number} · {command}", "status": labels.get(status, status),
                                 "route": route})
        except sqlite3.Error:
            pass
        if len(rows) >= 12:
            return rows
        try:
            with (self.database.parent / "voice-routing.jsonl").open("rb") as source:
                source.seek(max(0, source.seek(0, 2) - 64 * 1024))
                lines = source.read(64 * 1024).splitlines()
        except OSError:
            return rows
        seen_turns = set()
        for line in reversed(lines):
            try:
                entry = json.loads(line)["route"]
                turn_id = entry.get("turn_id")
                if turn_id and turn_id in seen_turns:
                    continue
                route = entry.get("tool") or entry.get("provider") or "Голосовой тракт"
                playback = {"pending": "озвучка не подтверждена", "failed": "сбой озвучки",
                            "interrupted": "озвучка прервана"}.get(entry.get("playback"))
                rows.append({"command": entry["recognized"], "status": labels.get(entry["result"], "Неизвестно"),
                             "route": f"{route} · {playback}" if playback else route})
                if turn_id:
                    seen_turns.add(turn_id)
            except (ValueError, KeyError, TypeError, AttributeError):
                continue
            if len(rows) >= 12:
                break
        return rows

    @Property(str, notify=changed)
    def answer(self):
        return self.last_answer

    @Property(str, notify=timerChanged)
    def timerStatus(self):
        if self.command_timer.isActive():
            remaining = (max(0, self.command_timer.remainingTime()) + 999) // 1000
            hours, remaining = divmod(remaining, 3600)
            minutes, seconds = divmod(remaining, 60)
            return f"Таймер {hours:02}:{minutes:02}:{seconds:02}"
        return self.timer_status

    @Property(bool, notify=timerChanged)
    def timerActive(self):
        return self.command_timer.isActive()

    @Slot()
    def cancelTimer(self):
        self.set_command_timer(0, "Таймер отменён")

    def set_command_timer(self, seconds, message):
        self.command_timer.stop()
        if seconds:
            self.command_timer.start(seconds * 1000)
        self.timer_status = message
        if self.timer_settings is not None:
            if seconds:
                self.timer_settings.setValue("timer/deadlineMs", str(int(time.time() * 1000) + seconds * 1000))
            else:
                self.timer_settings.remove("timer/deadlineMs")
            self.timer_settings.sync()
        self.timerChanged.emit()

    def restore_command_timer(self, settings):
        self.timer_settings = settings
        try:
            deadline = int(settings.value("timer/deadlineMs", 0))
        except (OverflowError, TypeError, ValueError):
            return
        if deadline <= 0:
            return
        remaining = deadline - int(time.time() * 1000)
        if remaining <= 0:
            self.set_command_timer(0, "Время вышло")
        elif remaining <= 86_400_000:
            self.command_timer.start(remaining)
            self.timerChanged.emit()

    def timer_expired(self):
        self.set_command_timer(0, "Время вышло")
        self.timerExpired.emit()

    @Property(bool, notify=changed)
    def canSpeakAnswer(self):
        return bool(self.last_answer.strip()) and self.last_answer == self.replayable_answer

    @Slot(float, float)
    def speakAnswer(self, speed, volume):
        if self.canSpeakAnswer:
            self.start_voice(["speak", "--speed", str(speed), "--volume", str(volume),
                              *self.selected_device("output", "--device")],
                             "audio_diagnostics.py", payload=self.last_answer[:800])

    @Property(str, notify=changed)
    def transcript(self):
        return self.transcript_text

    @Property(bool, notify=changed)
    def hasRecording(self):
        return bool(self.last_recording)

    @Slot(bool)
    def setRecordingEnabled(self, enabled):
        self.keep_recording = enabled
        if not enabled:
            self.last_recording = b""
        self.changed.emit()

    @Slot(bool)
    def setTranscriptLogging(self, enabled):
        if not self.busy and not self.listening_session:
            self.log_transcript = enabled

    @Slot()
    def replayRecording(self):
        if self.last_recording:
            self.start_voice(["replay", *self.selected_device("output", "--device")],
                             "audio_diagnostics.py", payload=self.last_recording)

    @Property(str, notify=changed)
    def timingStatus(self):
        whisper = self.timings.get("whisper", "Whisper")
        response = self.timings.get("response_label", "Ответ")
        return "  ·  ".join(f"{label} {self.timings[key]} мс" for key, label in
                           (("stt", whisper), ("llm", response), ("tts", "Piper")) if key in self.timings)

    @Property(str, notify=changed)
    def permissionStatus(self):
        return self.permission_text

    @Property(bool, notify=changed)
    def fixtureAvailable(self):
        return (ROOT / "state" / "voice-fixture.wav").is_file()

    @Property(bool, notify=changed)
    def busy(self):
        return self.voice.state() != QProcess.NotRunning

    @Property(bool, notify=changed)
    def listeningSession(self):
        return self.listening_session

    @Property(float, notify=changed)
    def micLevel(self):
        return self.level

    @Property("QStringList", notify=changed)
    def outputs(self):
        return [label for label, _ in self.output_devices]

    @Property("QStringList", notify=changed)
    def inputs(self):
        return [label for label, _ in self.input_devices]

    @Property(int, notify=changed)
    def inputSelection(self):
        return self.input_index

    @Property(int, notify=changed)
    def outputSelection(self):
        return self.output_index

    @Property(str, notify=changed)
    def deviceStatus(self):
        if self.input_index < 0:
            return "Микрофон недоступен или неоднозначен. Выберите вход заново и запустите вручную."
        return self.device_status

    def invalidate_input(self):
        self.input_index = -1
        if self.listening_session or (self.busy and self.capturing):
            self.stop_voice()
        self.changed.emit()

    def inputs_changed(self):
        # A disconnect/reconnect can produce the same final list.
        if self.input_index > 0:
            self.invalidate_input()
        self.input_devices = [("Автоматически", None)]
        self.input_keys = [None]
        self.changed.emit()
        self.discover_devices()

    @Slot()
    def discover_devices(self):
        if self.closing:
            return
        if self.scan.state() != QProcess.NotRunning:
            self.scan_pending = True
            return
        self.scan_timeout.start(10000)
        self.scan.start(sys.executable, ["-B", "-X", "utf8", str(ROOT / "audio_diagnostics.py"), "devices"])

    def scan_error(self, _error):
        self.scan_timeout.stop()
        if self.input_index > 0:
            self.invalidate_input()
        self.input_devices = [("Автоматически", None)]
        self.input_keys = [None]
        self.device_status = "Список аудиоустройств недоступен"
        self.changed.emit()

    def read_devices(self, code, _status):
        self.scan_timeout.stop()
        data = bytes(self.scan.readAllStandardOutput())
        if self.closing:
            return
        try:
            if code:
                raise ValueError()
            if not self.scan_pending:
                self.apply_devices(json.loads(data))
        except (AttributeError, KeyError, TypeError, ValueError):
            self.scan_error(None)
        if self.scan_pending:
            self.scan_pending = False
            QTimer.singleShot(0, self.discover_devices)

    def apply_devices(self, snapshot):
        permissions = snapshot.get("permissions", {})
        labels = {"allow": "разрешён", "deny": "запрещён", "unknown": "нет данных"}
        self.permission_text = "Микрофон Windows · " + " / ".join(
            name + ": " + labels.get(permissions.get(scope), "нет данных")
            for scope, name in (("machine", "ПК"), ("user", "профиль"), ("desktop", "приложения"))
        )
        previous = self.headset_present
        was_listening = (self.listening_session or self.busy) and self.headset_required
        keys = snapshot["input_keys"]
        if not isinstance(keys, list) or len(keys) != len(snapshot["input"]):
            raise ValueError
        inputs = [("Автоматически", None), *snapshot["input"]]
        if self.input_index > 0:
            key = self.input_keys[self.input_index]
            if keys.count(key) != 1:
                self.invalidate_input()
            else:
                self.input_index = keys.index(key) + 1
        self.input_devices = inputs
        self.input_keys = [None, *keys]

        selection = self.output_devices[self.output_index][0]
        self.output_devices = [("Автоматически", None), *snapshot["output"]]
        index = next((i for i, (name, _) in enumerate(self.output_devices) if name == selection), 0)
        if (self.busy or self.listening_session) and self.text_turn is None and self.output_index and not index:
            self.stop_voice()
        self.output_index = index
        has_input, has_output = (any("g733" in name.casefold() for name, _ in snapshot[direction])
                                 for direction in ("input", "output"))
        self.headset_present = has_input and has_output
        if previous is False and self.headset_present:
            self.device_status = "Вход и выход G733 доступны. Можно запустить голосовой диалог."
        elif self.headset_present:
            self.device_status = "Windows видит вход и выход G733. Сигнал проверяется вручную."
        else:
            missing = "выход" if has_input else "вход" if has_output else "вход и выход"
            self.device_status = f"G733: недоступен {missing}. Для диалога можно выбрать вход и выход вручную."
        if not self.headset_present and was_listening:
            if self.listening_session or (self.busy and not self.cancelled):
                self.stop_voice()
            self.voice_state = "Голосовой диалог остановлен: " + self.device_status
        self.changed.emit()

    @Slot(int)
    def selectOutput(self, index):
        if 0 <= index < len(self.output_devices):
            self.output_index = index
            self.changed.emit()

    @Slot(int)
    def selectInput(self, index):
        if self.busy or self.listening_session:
            return
        if 0 <= index < len(self.input_devices):
            if index and not self.input_keys[index]:
                self.invalidate_input()
                return
            self.input_index = index
            self.changed.emit()

    def selected_device(self, direction, flag, *, include_name=False):
        if direction == "input" and self.input_index < 0:
            raise ValueError(self.deviceStatus)
        name, index = getattr(self, f"{direction}_devices")[getattr(self, f"{direction}_index")]
        if index is None:
            return []
        if direction == "input":
            return [flag, str(index), "--input-key", self.input_keys[self.input_index],
                    *(["--input-name", name] if include_name else [])]
        return [flag, str(index), *([f"--{direction}-name", name] if include_name else [])]

    def refresh(self):
        if self.command_timer.isActive():
            self.timerChanged.emit()
        try:
            with closing(sqlite3.connect(self.database.as_uri() + "?mode=ro", uri=True, timeout=0.05)) as db:
                row = db.execute("SELECT state FROM roadmap_control").fetchone()
                counts = dict(db.execute("SELECT status,count(*) FROM jobs GROUP BY status"))
                active = db.execute(
                    "SELECT phase FROM heartbeat WHERE updated >= strftime('%s','now') - 15"
                ).fetchone()
            current = (row[0] if row else "DISABLED", counts.get("queued", 0),
                       counts.get("done", 0), active[0] if active else "")
        except sqlite3.Error:
            current = ("Нет данных", 0, 0, "")
        free = confirmation_status(self.database.parent)
        if current != self.snapshot or free != self.free_tier:
            self.snapshot = current
            self.free_tier = free
            self.changed.emit()

    def start_voice(self, args, script="voice_runtime.py", text=None, session_turn=False, payload=None):
        if self.busy or (self.listening_session and not session_turn):
            return False
        self.output_buffer = b""
        self.audio_metrics.clear()
        self.capturing = "--microphone" in args or args[:1] == ["mic"]
        self.headset_required = "--g733" in args and "--play" in args
        self.text_turn = text
        self.voice_payload = text if text is not None else payload
        if text is not None and close_command(text):
            args = [*args, "--hud-context"]
            self.voice_payload = self.close_session.context(text) + "\n" + text
        self.cancelled = False
        self.level = 0
        if not session_turn:
            self.timings = {}
        self.voice_state = "Подготовка аудио" if text is None else VOICE_STATES["processing"]
        self.voice_stage = "processing"
        self.voice.start(sys.executable, ["-B", "-X", "utf8", str(ROOT / script), *args])
        self.changed.emit()
        return True

    def send_text(self):
        if self.voice_payload is not None:
            data = self.voice_payload
            self.voice.write(data if isinstance(data, bytes) else data.encode("utf-8"))
            self.voice.closeWriteChannel()

    @Slot(str, result=bool)
    def submitText(self, text):
        text = text.strip()
        if not text or len(text) > 1500:
            return False
        args = ["--stdin", "--local"] if self.local_text else ["--stdin"]
        return self.start_voice(args, "assistant.py", text)

    @Slot()
    def toggleMicrophone(self):
        if self.busy or self.listening_session:
            self.stop_voice()
        elif not self.input_ready():
            return
        elif self.headset_present is False and not (self.input_index and self.output_index):
            self.voice_state = self.device_status
            self.discover_devices()
            self.changed.emit()
        else:
            self.listening_session = True
            self.unsuccessful_turns = 0
            self.voice_history.clear()
            self.voice_cloud_history.clear()
            self.previous_voice_reply = ""
            self.timings = {}
            self.next_voice_turn()

    @Slot(float, float, bool, bool)
    def setVoiceOptions(self, speed, volume, barge, cloud):
        if not self.busy and not self.listening_session:
            self.voice_options = (speed, volume, barge, cloud)

    def next_voice_turn(self):
        if self.listening_session and not self.start_audio_turn(continuous=True):
            self.stop_voice()

    @Slot()
    def speakOnce(self):
        if self.busy or self.listening_session or not self.input_ready():
            return
        if self.headset_present is False and not (self.input_index and self.output_index):
            self.voice_state = self.device_status
            self.discover_devices()
            self.changed.emit()
            return
        self.start_audio_turn(continuous=False)

    def input_ready(self):
        if self.closing:
            return False
        if self.input_index < 0:
            self.voice_state = self.deviceStatus
            self.changed.emit()
            return False
        return True

    def start_audio_turn(self, *, continuous):
        if not self.input_ready():
            return False
        speed, volume, barge, cloud = self.voice_options
        input_name = self.input_devices[self.input_index][0] if self.input_index else ""
        output_name = self.output_devices[self.output_index][0] if self.output_index else ""
        manual_pair = bool(input_name and output_name)
        g733_pair = not manual_pair or all("g733" in name.casefold() for name in (input_name, output_name))
        payload = json.dumps({"local": self.voice_history, "cloud": self.voice_cloud_history,
                              "previous_reply": self.previous_voice_reply},
                             ensure_ascii=False) if continuous else None
        return self.start_voice(
            ["--microphone", "--play", "--vad", "--speed", str(speed), "--volume", str(volume),
             *(["--g733"] if g733_pair else []),
             *(["--context-stdin"] if continuous else []),
             *(["--local"] if self.local_text or not cloud else []),
             *(["--barge-in"] if continuous and barge and g733_pair else []),
             *(["--keep-recording"] if self.keep_recording else []),
             *(["--omit-transcript"] if not self.log_transcript else []),
             *self.selected_device("input", "--input-device", include_name=True),
             *self.selected_device("output", "--output-device", include_name=True)],
            session_turn=continuous, payload=payload,
        )

    @Slot()
    def testMicrophone(self):
        if self.input_ready():
            self.start_voice(["mic", *self.selected_device("input", "--device")],
                             "audio_diagnostics.py")

    @Slot()
    def testRecognition(self):
        if not self.input_ready():
            return
        self.start_voice(["--microphone", "--vad", "--stt-only", "--local",
                          *(["--g733"] if not self.input_index else []),
                          *(["--keep-recording"] if self.keep_recording else []),
                          *self.selected_device("input", "--input-device", include_name=True)])

    @Slot()
    def testSpeakers(self):
        self.start_voice(["tts", *self.selected_device("output", "--device")], "audio_diagnostics.py")

    @Slot()
    def tryFixture(self):
        fixture = ROOT / "state" / "voice-fixture.wav"
        if fixture.is_file():
            self.start_voice(["--wav", str(fixture), "--local"])

    def stop_voice(self):
        if self.busy and self.text_turn is not None:
            self.close_session = CloseSession()
        was_listening = self.listening_session
        self.listening_session = False
        self.voice_stage = "idle"
        self.voice_history.clear()
        self.voice_cloud_history.clear()
        self.previous_voice_reply = ""
        self.resume_timer.stop()
        if self.busy:
            self.cancelled = True
            self.voice.kill()
            self.level = 0
            self.voice_state = "Запрос отменён" if self.text_turn is not None else "Микрофон выключен"
            self.changed.emit()
        elif was_listening:
            self.voice_state = "Микрофон выключен"
            self.changed.emit()

    @Property(QObject, constant=True)
    def ocr(self):
        return self._ocr

    @Property(QObject, constant=True)
    def hints(self):
        return self._hints

    def shutdown(self):
        self.closing = True
        self.scan_timeout.stop()
        self.stop_voice()
        self._hints.shutdown()
        self._ocr.shutdown()
        for process in (self.voice, self.scan):
            if process.state() != QProcess.NotRunning:
                process.kill()
                process.waitForFinished(1500)

    def read_voice(self):
        self.output_buffer += bytes(self.voice.readAllStandardOutput())
        while b"\n" in self.output_buffer:
            line, _, self.output_buffer = self.output_buffer.partition(b"\n")
            if self.cancelled:
                continue
            try:
                payload = json.loads(line)
                if self.text_turn is None or payload.get("event") == "plan_progress":
                    self.apply_event(payload)
                else:
                    answer = payload.get("answer")
                    if payload["source"] == "windows" and "data" in payload:
                        answer = json.dumps(payload["data"], ensure_ascii=False)
                    if isinstance(answer, str) and answer:
                        self.apply_event({"event": "answer", "question": self.text_turn,
                                          "answer": answer, "provider": payload["source"],
                                          "fallback_reason": payload.get("fallback_reason"), "action": payload.get("action"),
                                          "timer_seconds": payload.get("timer_seconds")})
                        self.apply_event({"event": "done"})
            except ValueError:
                continue

    @Property(str, notify=changed)
    def audioMetrics(self):
        return "  ·  ".join(self.audio_metrics.values())

    def update_audio_metrics(self, event, message):
        if event == "voice_window":
            seen, kept = message.get("captured_blocks"), message.get("retained_blocks")
            if type(seen) is int and type(kept) is int and 0 <= kept <= seen <= 120:
                suffix = " (лимит времени)" if message.get("timeout") is True else ""
                self.audio_metrics[event] = f"VAD оставил {kept}/{seen} блоков{suffix}"
            return
        frames, rate = message.get("frames"), message.get("sample_rate")
        if not (type(frames) is int and type(rate) is int and 0 < rate <= 384000 and 0 <= frames <= rate * 300):
            return
        duration = round(frames * 1000 / rate)
        if event == "whisper_input":
            self.audio_metrics[event] = f"Whisper {duration} мс ({rate} Гц)"
        else:
            peak = message.get("peak")
            if type(peak) is int and 0 <= peak <= 32768:
                self.audio_metrics[event] = f"PCM {duration} мс, пик {peak}"

    def apply_event(self, message):
        event = message.get("event")
        if event == "listening":
            self.audio_metrics.clear()
        if event in ("capture_metrics", "voice_window", "whisper_input"):
            self.update_audio_metrics(event, message)
            self.changed.emit()
            return
        if event == "plan_progress":
            self.last_answer = f"Шаг {message['step']} из {message['total']} · {message['command']}\n{message['detail']}"
            self.changed.emit()
            self.planChanged.emit()
            return
        if event == "voice_stopped":
            self.listening_session = False
            self.resume_timer.stop()
            self.voice_history.clear()
            self.voice_cloud_history.clear()
            self.previous_voice_reply = ""
            self.level = 0
            self.voice_stage = "idle"
            self.last_answer = self.voice_state = message["message"]
            self.changed.emit()
            return
        stage = {"listening": "listening", "recognizing": "processing", "thinking": "processing",
                 "answer": "processing", "speaking": "speaking", "error": "error",
                 "done": "idle", "recognized": "idle", "mic_checked": "idle",
                 "speaker_checked": "idle", "no_speech": "idle", "interrupted": "idle",
                 "device_wait": "idle", "model_unavailable": "idle", "speech_unavailable": "idle"}.get(event)
        if stage is not None:
            self.voice_stage = stage
        if event == "recognizing":
            self.timings = {}
        if event == "stt_backend":
            self.timings["whisper"] = {"cuda": "Whisper GPU", "cpu": "Whisper CPU"}.get(
                message.get("device"), "Whisper")
            if message.get("fallback") and message.get("device") == "cpu":
                self.timings["whisper"] += " (после сбоя GPU)"
        if event == "recording":
            if self.keep_recording and len(message["wav64"]) <= 8 * 1024 * 1024:
                self.last_recording = base64.b64decode(message["wav64"], validate=True)
                self.transcript_text = ""
                self.changed.emit()
            return
        if event == "level":
            self.level = min(1.0, max(0.0, message["peak"] / 12000))
        elif event in ("error", "done", "model_unavailable", "speech_unavailable"):
            self.level = 0
        if event in ("thinking", "recognized"):
            self.transcript_text = message["question"]
        if event == "latency" and message.get("phase") in ("stt", "llm", "tts"):
            self.timings[message["phase"]] = message["ms"]
        if event == "answer":
            seconds = message.get("timer_seconds")
            if message.get("action") == "timer" and type(seconds) is int and 0 <= seconds <= 86400:
                self.set_command_timer(seconds, message["answer"])
            reset_context = message.get("action") == "reset_voice_context" and message.get("status") == "ok"
            if reset_context:
                self.voice_history.clear()
                self.voice_cloud_history.clear()
                self.previous_voice_reply = ""
            elif self.listening_session and self.text_turn is None and message.get("action") != "repeat_reply":
                self.previous_voice_reply = message["answer"][:800]
            self.timings["response_label"] = "Windows" if message["provider"] == "windows" else "Модель"
            self.provider_name = {"gemini": "Gemini", "ollama": "Ollama"}.get(message["provider"], "Локально")
            reason = message.get("fallback_reason")
            detail = FALLBACK_NAMES.get(reason)
            if detail is None and isinstance(reason, str) and reason.startswith("http_"):
                detail = "Gemini вернула HTTP " + reason.removeprefix("http_")
            self.fallback = ("Переход на Ollama: " + detail) if detail else ""
            self.last_answer = message["answer"]
            self.replayable_answer = self.last_answer
            self.commands = [message["question"], *self.commands][:5]
            if self.listening_session and self.text_turn is None and message["provider"] != "windows" and not reset_context:
                turn = (
                    {"role": "user", "content": message["question"][:1500]},
                    {"role": "assistant", "content": message["answer"][:1500]},
                )
                self.voice_history.extend(turn)
                del self.voice_history[:-12]
                if message["provider"] == "gemini":
                    self.voice_cloud_history.extend(turn)
                    del self.voice_cloud_history[:-12]
        self.voice_state = message.get("message", VOICE_STATES.get(event, self.voice_state))
        self.changed.emit()

    def voice_finished(self, code, _status):
        self.read_voice()
        if self.listening_session and not self.cancelled:
            retryable = code in (2, MODEL_UNAVAILABLE_EXIT, SPEECH_UNAVAILABLE_EXIT)
            self.unsuccessful_turns = self.unsuccessful_turns + 1 if retryable else 0
            if (retryable or code in (0, 3)) and self.unsuccessful_turns < 3:
                # The child has closed input and completed blocking playback before this timer is armed.
                self.resume_timer.start(750)
            else:
                self.listening_session = False
                if self.unsuccessful_turns >= 3:
                    self.voice_state = "Прослушивание остановлено после трёх попыток без ответа."
        if code and not self.cancelled and self.voice_state in ("Подготовка аудио", *VOICE_STATES.values()):
            self.voice_stage = "error"
            self.voice_state = (
                "Не удалось получить ответ. Проверьте Ollama и текст команды."
                if self.text_turn is not None else "Голосовой цикл недоступен. Проверьте устройства и модели."
            )
        self.changed.emit()
        if self.text_turn is None:
            self.planChanged.emit()

    def voice_error(self, _error):
        if not self.cancelled:
            self.voice_stage = "error"
            self.listening_session = False
            self.resume_timer.stop()
            self.voice_state = "Не удалось запустить обработку запроса."
            self.changed.emit()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--check-voice", action="store_true")
    parser.add_argument("--check-text", action="store_true")
    parser.add_argument("--check-dialogue", action="store_true")
    parser.add_argument("--check-free-tier", action="store_true")
    parser.add_argument("--check-screen", action="store_true")
    parser.add_argument("--check-recording", action="store_true")
    parser.add_argument("--check-core", action="store_true")
    parser.add_argument("--check-route-panel", action="store_true")
    parser.add_argument("--check-preferences", action="store_true")
    parser.add_argument("--db", type=Path, default=ROOT / "state" / "queue.sqlite3")
    args = parser.parse_args()
    testing = (args.check or args.check_voice or args.check_text or args.check_dialogue
               or args.check_free_tier or args.check_screen or args.check_recording or args.check_core
               or args.check_route_panel or args.check_preferences)
    if testing and not args.check_screen:
        os.environ["QT_QPA_PLATFORM"] = "offscreen"
        os.environ["QT_QUICK_BACKEND"] = "software"
    QQuickStyle.setStyle("Material")
    app = QGuiApplication(sys.argv[:1])
    instance_lock = None
    if not testing:
        state = ROOT / "state"
        state.mkdir(exist_ok=True)
        instance_lock = QLockFile(str(state / "hud.lock"))
        instance_lock.setStaleLockTime(0)
        if not instance_lock.tryLock(0):
            return 0
    engine = QQmlApplicationEngine()
    model = Dashboard(args.db.resolve(), local_text=testing)
    metrics = SystemMetrics(app)
    engine.rootContext().setContextProperty("dashboard", model)
    engine.rootContext().setContextProperty("systemMetrics", metrics)
    engine.load(QUrl.fromLocalFile(str(ROOT / "hud.qml")))
    if not engine.rootObjects():
        return 1
    window = engine.rootObjects()[0]
    model.timerExpired.connect(lambda: window.alert(3000))
    if testing and not args.check_screen:
        window.setFlag(Qt.WindowType.FramelessWindowHint)
    settings = None
    if not testing:
        settings_path = ROOT / "state" / "hud.ini"
        settings_path.parent.mkdir(parents=True, exist_ok=True)
        settings = QSettings(str(settings_path), QSettings.IniFormat)
        load_hud_preferences(window, settings)
        model.restore_command_timer(settings)
        app.aboutToQuit.connect(lambda: save_hud_preferences(window, settings))
    placement = Placement(app, window, settings)
    window.show()
    timer = QTimer()
    timer.timeout.connect(model.refresh)
    timer.start(1000)
    app.aboutToQuit.connect(model.shutdown)
    app.aboutToQuit.connect(metrics.shutdown)
    if not testing:
        QTimer.singleShot(0, model.discover_devices)
        try:
            from PySide6.QtMultimedia import QMediaDevices

            monitor = QMediaDevices(model)
            monitor.audioInputsChanged.connect(model.inputs_changed)
            monitor.audioOutputsChanged.connect(model.discover_devices)
        except ImportError:
            scan_timer = QTimer(model)
            scan_timer.timeout.connect(model.discover_devices)
            scan_timer.start(10000)
    if testing:
        app.processEvents()
        primary = screen_rect(app.primaryScreen())
        expected = place(None, (window.width(), window.height()), [primary], primary)
        if abs(window.x() - expected[0]) > 8 or abs(window.y() - expected[1]) > 8:
            return 1
        window.setPosition(-20000, -20000)
        placement.ensure_visible()
        restored = (window.x(), window.y(), window.width(), window.height())
        if intersection(restored, primary) != restored[2] * restored[3]:
            return 1
        label = window.findChild(QObject, "phaseLabel")
        rendered = label.property("text") if label is not None else ""
        if model.phase == "Нет данных" or model.phase != rendered:
            return 1
        mic_button = window.findChild(QObject, "microphoneButton")
        voice_label = window.findChild(QObject, "voiceStateLabel")
        roles_label = window.findChild(QObject, "rolesLabel")
        meter = window.findChild(QObject, "microphoneMeter")
        mic_test = window.findChild(QObject, "microphoneTest")
        speaker_test = window.findChild(QObject, "speakerTest")
        model.apply_event({"event": "listening"})
        model.apply_event({"event": "level", "peak": 6000})
        app.processEvents()
        if (mic_button is None or voice_label is None or voice_label.property("text") != "Слушаю"
                or mic_test is None or speaker_test is None or meter is None or meter.property("value") != 0.5):
            return 1
        if roles_label is None or "Reviewer" not in roles_label.property("text"):
            return 1
        model.apply_devices({"input": [], "input_keys": [], "output": []})
        if "недоступен" not in model.deviceStatus or model.busy:
            return 1
        model.apply_devices({"input": [("Logitech G733", 7)], "input_keys": ["test"], "output": [("Выход G733", 9)]})
        model.selectInput(1)
        model.selectOutput(1)
        if (model.selected_device("input", "--device") != ["--device", "7", "--input-key", "test"]
                or model.selected_device("output", "--device") != ["--device", "9"]
                or "Можно запустить" not in model.deviceStatus):
            return 1
        model.apply_devices({"input": [], "input_keys": [], "output": []})
        if model.inputSelection != -1 or model.outputSelection or model.busy:
            return 1
        model.selectInput(0)
        if args.check_voice or args.check_text:
            loop = QEventLoop()
            model.voice.finished.connect(loop.quit)
            model.voice.errorOccurred.connect(loop.quit)
            QTimer.singleShot(26000, loop.quit)
            if args.check_text:
                editor = window.findChild(QObject, "textPrompt")
                button = window.findChild(QObject, "textSend")
                if editor is None or button is None:
                    return 1
                editor.setProperty("text", "Сколько минут в одном часе? Ответь цифрой.")
                if not QMetaObject.invokeMethod(button, "click") or not model.busy:
                    return 1
            else:
                model.tryFixture()
            loop.exec()
            if model.busy:
                model.stop_voice()
                model.voice.waitForFinished(1000)
                return 1
            if model.voice_state != VOICE_STATES["done"] or model.provider != "Ollama" or not model.history:
                return 1
            if args.check_text and ("60" not in model.answer or "минут" not in model.history[0]):
                return 1
            if args.check_text:
                help_button = window.findChild(QObject, "textHelp")
                if help_button is None or not QMetaObject.invokeMethod(help_button, "click") or not model.busy:
                    return 1
                loop.exec()
                if model.busy:
                    model.stop_voice()
                    model.voice.waitForFinished(1000)
                    return 1
                if "Установи громкость" not in model.answer or model.history[0] != "/help":
                    return 1
            if args.check_voice and "микрофон" not in model.history[0].casefold():
                return 1
        else:
            model.apply_event({"event": "answer", "question": "Тест", "answer": "Готово", "provider": "ollama"})
            app.processEvents()
            if model.provider != "Ollama" or model.history != ["Тест"]:
                return 1
        if args.check_dialogue:
            from unittest.mock import patch

            timer_loop = QEventLoop()
            alerts = []
            model.timerExpired.connect(lambda: alerts.append(True))
            model.command_timer.timeout.connect(timer_loop.quit)
            if not model.submitText("Поставь таймер на 1 секунду"):
                return 1
            if args.check_screen:
                window.showMinimized()
            QTimer.singleShot(4000, timer_loop.quit)
            timer_loop.exec()
            if model.timerStatus != "Время вышло" or model.command_timer.isActive() or alerts != [True]:
                return 1
            if args.check_screen:
                if window.windowState() != Qt.WindowState.WindowMinimized:
                    return 1
                window.showNormal()
                app.processEvents()
            cancel_timer = window.findChild(QObject, "cancelCommandTimer")
            model.apply_event({"event": "answer", "question": "Таймер", "answer": "Таймер на 1 секунду.",
                               "provider": "windows", "action": "timer", "timer_seconds": 1})
            if model.timerStatus != "Таймер 00:00:01" or not cancel_timer or not cancel_timer.property("visible"):
                return 1
            if not QMetaObject.invokeMethod(cancel_timer, "click") or model.timerActive:
                return 1
            QTimer.singleShot(1200, timer_loop.quit)
            timer_loop.exec()
            if model.timerStatus != "Таймер отменён" or alerts != [True]:
                return 1
            model.text_turn = None

            model.apply_devices({"input": [("Logitech G733", 7)], "input_keys": ["test"], "output": [("G733", 9)]})
            with patch.object(model, "start_voice", return_value=True) as launch:
                single = window.findChild(QObject, "speakOnceButton")
                logging_toggle = window.findChild(QObject, "routeTranscriptLogging")
                if logging_toggle is None or not QMetaObject.invokeMethod(logging_toggle, "click"):
                    return 1
                if single is None or not QMetaObject.invokeMethod(single, "click") or model.listeningSession:
                    return 1
                if (not {"--microphone", "--omit-transcript"} <= set(launch.call_args.args[0])
                        or "--context-stdin" in launch.call_args.args[0]):
                    return 1
                model.voice_finished(0, None)
                if model.resume_timer.isActive():
                    return 1
                if not QMetaObject.invokeMethod(mic_button, "click") or not model.listeningSession:
                    return 1
                if "--local" not in launch.call_args.args[0] or "--g733" not in launch.call_args.args[0]:
                    return 1
                if "--vad" not in launch.call_args.args[0] or any(json.loads(launch.call_args.kwargs["payload"]).values()):
                    return 1
                model.apply_event({"event": "plan_progress", "step": 1, "total": 2,
                                   "command": "Открой Калькулятор", "detail": "Выполняется."})
                if "Шаг 1 из 2" not in model.answer or model.resume_timer.isActive():
                    return 1
                model.apply_event({"event": "latency", "phase": "tts", "ms": 999})
                model.apply_event({"event": "recognizing"})
                model.apply_event({"event": "stt_backend", "device": "cpu", "fallback": True})
                model.apply_event({"event": "latency", "phase": "stt", "ms": 120})
                model.apply_event({"event": "latency", "phase": "llm", "ms": 60})
                model.apply_event({"event": "answer", "question": "Команда", "answer": "Папка открыта", "provider": "windows"})
                if model.timingStatus != "Whisper CPU (после сбоя GPU) 120 мс  ·  Windows 60 мс" or model.voice_history:
                    return 1
                model.apply_event({"event": "answer", "question": "Вопрос", "answer": "Ответ", "provider": "ollama"})
                if model.resume_timer.isActive():
                    return 1
                model.voice_finished(0, None)
                if not model.resume_timer.isActive():
                    return 1
                model.next_voice_turn()
                context = json.loads(launch.call_args.kwargs["payload"])
                if context["local"][-1]["content"] != "Ответ" or context["cloud"] or context["previous_reply"] != "Ответ":
                    return 1
                model.apply_event({"event": "answer", "question": "Облачный вопрос", "answer": "Облачный ответ",
                                   "provider": "gemini"})
                model.next_voice_turn()
                context = json.loads(launch.call_args.kwargs["payload"])
                if context["cloud"] != context["local"][-2:] or len(context["local"]) != 4:
                    return 1
                model.apply_event({"event": "answer", "question": "Начни новый диалог", "answer": "Готово",
                                   "provider": "windows", "action": "reset_voice_context", "status": "ok"})
                model.next_voice_turn()
                if any(json.loads(launch.call_args.kwargs["payload"]).values()) or not model.listeningSession:
                    return 1
                for attempt in range(3):
                    if attempt == 1:
                        model.apply_event({"event": "speech_unavailable", "message": "Ответ доступен в HUD."})
                        model.voice_finished(SPEECH_UNAVAILABLE_EXIT, None)
                    else:
                        model.apply_event({"event": "model_unavailable", "message": "Ollama недоступна."})
                        model.voice_finished(MODEL_UNAVAILABLE_EXIT, None)
                    if model.listeningSession != (attempt < 2) or model.resume_timer.isActive() != (attempt < 2):
                        return 1
                    model.resume_timer.stop()
                QMetaObject.invokeMethod(mic_button, "click")
                model.headset_required = True
                model.apply_devices({"input": [("Logitech G733", 7)], "input_keys": ["test"], "output": []})
                if model.listeningSession or model.resume_timer.isActive():
                    return 1
                if "выход" not in model.deviceStatus:
                    return 1
                launch.reset_mock()
                model.apply_devices({"input": [("Logitech G733", 8)], "input_keys": ["new"], "output": [("G733", 10)]})
                if model.listeningSession or launch.called:
                    return 1
                QMetaObject.invokeMethod(mic_button, "click")
                if not model.listeningSession or not launch.called:
                    return 1
                QMetaObject.invokeMethod(mic_button, "click")
                if model.listeningSession or model.resume_timer.isActive():
                    return 1
                QMetaObject.invokeMethod(mic_button, "click")
                model.apply_event({"event": "answer", "question": "Вопрос", "answer": "Ответ", "provider": "ollama"})
                model.apply_event({"event": "voice_stopped", "message": "Микрофон выключен."})
                model.voice_finished(0, None)
                if model.listeningSession or model.resume_timer.isActive() or model.voice_history:
                    return 1
                model.apply_devices({"input": [("Тестовый вход", 5)], "input_keys": ["manual"],
                                     "output": [("Тестовый выход", 6)]})
                model.selectInput(1)
                model.selectOutput(1)
                QMetaObject.invokeMethod(single, "click")
                manual_args = launch.call_args.args[0]
                if "--g733" in manual_args or not {"Тестовый вход", "Тестовый выход"} <= set(manual_args):
                    return 1
                recognition = window.findChild(QObject, "recognitionTest")
                if recognition is None or not QMetaObject.invokeMethod(recognition, "click"):
                    return 1
                recognition_args = launch.call_args.args[0]
                if (not {"--stt-only", "--input-name", "Тестовый вход", "--input-key", "manual"} <= set(recognition_args)
                        or {"--g733", "--output-device"} & set(recognition_args)):
                    return 1
        if args.check_free_tier:
            model.free_tier = ("Gemini", "Free Tier истекает через 15 мин.", True, True)
            model.apply_event({"event": "answer", "question": "Проверка", "answer": "Готово", "provider": "ollama",
                               "fallback_reason": "http_429"})
            app.processEvents()
            status = window.findChild(QObject, "freeTierStatus")
            fallback = window.findChild(QObject, "fallbackLabel")
            renewal = window.findChild(QObject, "renewFreeTier")
            dialog = window.findChild(QObject, "freeTierDialog")
            if (not all((status, fallback, renewal, dialog)) or "истекает" not in status.property("text")
                    or "лимите" not in fallback.property("text") or model.provider != "Ollama"
                    or not QMetaObject.invokeMethod(renewal, "click") or not dialog.property("visible")):
                return 1
            QMetaObject.invokeMethod(dialog, "reject")
        if args.check_recording:
            from unittest.mock import patch

            replay = window.findChild(QObject, "replayRecording")
            wav = silent_wav()
            message = {"event": "recording", "wav64": base64.b64encode(wav).decode("ascii")}
            model.apply_event(message)
            if replay is None or replay.property("enabled") or model.hasRecording:
                return 1
            model.setRecordingEnabled(True)
            model.apply_devices({"input": [], "input_keys": [], "output": [("G733", 9)]})
            model.selectOutput(1)
            model.apply_event(message)
            model.apply_event({"event": "recognized", "question": "Для чего нужен микрофон?"})
            with patch.object(model, "start_voice") as launch:
                transcript = window.findChild(QObject, "recognizedText")
                if (transcript is None or "Для чего нужен микрофон?" not in transcript.property("text")
                        or not replay.property("enabled") or not QMetaObject.invokeMethod(replay, "click")):
                    return 1
                launch.assert_called_once_with(["replay", "--device", "9"], "audio_diagnostics.py", payload=wav)
                launch.reset_mock()
                literal_answer = "<b>Проверяем ответ</b>"
                model.apply_event({"event": "answer", "question": "Проба", "answer": literal_answer, "provider": "windows"})
                answer_text = window.findChild(QObject, "answerText")
                if answer_text is None or answer_text.property("text") != literal_answer:
                    return 1
                format_value, undefined = QQmlExpression(engine.rootContext(), answer_text, "Number(textFormat)").evaluate()
                if undefined or format_value != Qt.TextFormat.PlainText.value:
                    return 1
                speak = window.findChild(QObject, "speakAnswerButton")
                if speak is None or not speak.property("visible") or not QMetaObject.invokeMethod(speak, "click"):
                    return 1
                voice_args, script = launch.call_args.args
                if voice_args[0] != "speak" or voice_args[-2:] != ["--device", "9"] or script != "audio_diagnostics.py":
                    return 1
                if launch.call_args.kwargs["payload"] != literal_answer:
                    return 1
            model.setRecordingEnabled(False)
            if model.hasRecording or replay.property("enabled"):
                return 1
        if args.check_core:
            core = window.findChild(QObject, "voiceCore")
            panel = window.findChild(QObject, "detailPanel")
            toggle = window.findChild(QObject, "layoutMode")
            if panel is None or toggle is None or panel.property("visible"):
                return 1
            QMetaObject.invokeMethod(toggle, "click")
            app.processEvents()
            if not panel.property("visible") or core.property("width") < 160:
                return 1
            QMetaObject.invokeMethod(toggle, "click")
            app.processEvents()
            if panel.property("visible"):
                return 1
            for event, stage, active in (("listening", "listening", True), ("recognizing", "processing", True),
                                         ("speaking", "speaking", True), ("error", "error", False),
                                         ("done", "idle", False)):
                model.apply_event({"event": event})
                app.processEvents()
                if core is None or core.property("stage") != stage or core.property("active") != active:
                    return 1
            model.apply_event({"event": "listening"})
            model.apply_event({"event": "level", "peak": 6000})
            if core.property("inputLevel") != 0.5:
                return 1
            orbit = window.findChild(QObject, "voiceCoreOrbit")
            loop = QEventLoop()
            initial_rotation = orbit.property("rotation")
            QTimer.singleShot(150, loop.quit)
            loop.exec()
            if initial_rotation == orbit.property("rotation"):
                return 1
            window.hide()
            app.processEvents()
            if core.property("active"):
                return 1
        if args.check_route_panel:
            from unittest.mock import patch
            import tempfile
            import text_plan

            with tempfile.TemporaryDirectory() as temporary:
                route = {"recognized": "Контрольная команда", "result": "ok", "tool": "open_folder", "turn_id": "test"}
                path = Path(temporary) / "voice-routing.jsonl"
                path.write_text("\n".join(json.dumps({"route": {**route, "playback": status}}, ensure_ascii=False)
                                          for status in ("pending", "done")) + "\n{\n", encoding="utf-8")
                with patch.object(text_plan, "DATABASE", path.with_name("text-plans.sqlite3")), patch(
                    "app_tools.windows_app", return_value={"status": "missing"},
                ), patch("folder_tools.open_folder") as open_folder:
                    result = text_plan.run_plan("Открой Калькулятор, затем открой документы", voice=True)
                    if result["status"] != "partial" or open_folder.called:
                        return 1
                with patch.object(model, "database", path.with_name("queue.sqlite3")):
                    entries = model.recentVoiceRoutes()
                    if ([entry["status"] for entry in entries] != ["Не найдено", "Пропущено", "Выполнено"]
                            or "План остановлен на ошибке" not in entries[0]["route"]):
                        return 1
                    mode = window.findChild(QObject, "layoutMode")
                    button = window.findChild(QObject, "routeTab")
                    history = window.findChild(QObject, "routeHistory")
                    if not mode or not button or not history:
                        return 1
                    QMetaObject.invokeMethod(mode, "click")
                    QMetaObject.invokeMethod(button, "click")
                    app.processEvents()
                    if not history.property("visible") or history.property("count") != 3:
                        return 1
        if args.check_preferences:
            import tempfile

            with tempfile.TemporaryDirectory() as temporary:
                path = str(Path(temporary) / "hud.ini")
                timer_settings = QSettings(path, QSettings.IniFormat)
                model.restore_command_timer(timer_settings)
                model.set_command_timer(10, "Таймер на 10 секунд.")
                restarted = Dashboard(model.database, local_text=True)
                restarted.restore_command_timer(QSettings(path, QSettings.IniFormat))
                if not restarted.timerActive or not 1 <= restarted.command_timer.remainingTime() <= 10000:
                    return 1
                model.command_timer.stop()
                restarted.cancelTimer()
                if timer_settings.contains("timer/deadlineMs"):
                    return 1
                timer_settings.setValue("timer/deadlineMs", str(int(time.time() * 1000) - 1000))
                timer_settings.sync()
                restarted.restore_command_timer(QSettings(path, QSettings.IniFormat))
                if restarted.timerActive or restarted.timerStatus != "Время вышло":
                    return 1
                window.setProperty("expanded", True)
                setting = window.findChild(QObject, "animationSetting")
                if setting is None or not QMetaObject.invokeMethod(setting, "click"):
                    return 1
                window.setProperty("metricIntervalIndex", 2)
                window.setProperty("logVoiceTranscript", False)
                save_hud_preferences(window, QSettings(path, QSettings.IniFormat))
                window.setProperty("logVoiceTranscript", True)
                window.setProperty("animationsEnabled", True)
                window.setProperty("expanded", False)
                window.setProperty("metricIntervalIndex", 0)
                load_hud_preferences(window, QSettings(path, QSettings.IniFormat))
                if window.property("logVoiceTranscript") or model.log_transcript:
                    return 1
                model.apply_event({"event": "listening"})
                core = window.findChild(QObject, "voiceCore")
                if (not window.property("expanded") or window.property("animationsEnabled")
                        or core.property("active") or metrics.timer.interval() != 5000):
                    return 1
        if args.check_core:
            model.apply_event({"event": "whisper_input", "frames": 8000, "sample_rate": 16000})
            app.processEvents()
            audio_label = window.findChild(QObject, "audioMetrics")
            if audio_label is None or "Whisper 500 мс" not in audio_label.property("text"):
                return 1
        timing_label = window.findChild(QObject, "timingStatus")
        diagnostic_ui = bool(window.findChild(QObject, "recognitionTest")
                             and window.findChild(QObject, "permissionStatus")
                             and timing_label and {"stt", "llm", "tts"} <= model.timings.keys()
                             and str(model.timings["stt"]) in timing_label.property("text"))
        print(json.dumps({"qml": True, "phase": rendered, "completed": model.completed,
                          "controls": True, "voice_states": True, "voice_fixture": args.check_voice,
                          "text_fixture": args.check_text,
                          "dialogue_controls": args.check_dialogue,
                          "voice_core": args.check_core,
                          "route_panel": args.check_route_panel,
                          "preferences": args.check_preferences,
                          "recording_controls": args.check_recording,
                          "diagnostic_ui": diagnostic_ui,
                          "free_tier_controls": args.check_free_tier,
                          "audio_controls": True, "placement": True, "device_selection": True,
                          "screen": "windows" if args.check_screen else "offscreen"}))
        return 0
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
