# Дорожная карта JARVIS X

Supervisor читает этапы по порядку, начиная с исследования. Идентификаторы этапов постоянны. SQLite хранит фактическое состояние этапов и историю решений. Команда `roadmap` показывает их вместе с этой картой.

Фоновая разработка сейчас ограничена проверенными обработчиками. В карте можно хранить этапы, которые ждут разрешения или реализации обработчика. Supervisor продолжает независимые проверки, когда такой этап заблокирован.

Текущий приоритет — проверяемые многошаговые текстовые команды Windows 11. Следующий разрешённый этап — проверка истории прерванного плана. Проверка диалога сохранения Блокнота остаётся независимой. Голосовые проверки и косметические задачи HUD приостановлены. Конечный лимит фоновых задач этой версии карты — 56 с учётом накопленной истории.

```json
[
  {
    "id": "research-foundation",
    "title": "Сверить исследования Stella, Astra и Vesper и выбор архитектуры",
    "handler": "research",
    "depends": [],
    "criteria": ["COMPARISON.md содержит сравнение четырёх проектов и оценки", "Решение по архитектуре и граница доказательств Astra указаны"],
    "constraints": ["Только чтение публичных источников", "Без исполнения скачанного кода", "MARK VII доступен только для чтения"],
    "block": ""
  },
  {
    "id": "live-gemini",
    "title": "Проверить реальный вызов Gemini",
    "handler": "verify-gemini-free",
    "depends": ["research-foundation"],
    "criteria": ["Получен облачный ответ и проверено резервирование"],
    "constraints": ["Один минимальный запрос на подтверждённый профиль Free Tier без биллинга", "Ключ хранится через Windows DPAPI", "Без повторного запроса после ошибки"],
    "block": ""
  },
  {
    "id": "verify-text-core",
    "title": "Проверить текстовое ядро Windows, Ollama и SQLite",
    "handler": "verify-text",
    "depends": ["research-foundation"],
    "criteria": ["Windows возвращает номер сборки", "Локальная Ollama проходит контрольный вопрос", "SQLite сохраняет, находит и очищает тестовую реплику"],
    "constraints": ["Системное действие только для чтения", "Только локальная модель и временная тестовая база"],
    "block": ""
  },
  {
    "id": "voice-fixture",
    "title": "Проверить локальное распознавание русского WAV",
    "handler": "verify-voice-fixture",
    "depends": ["verify-text-core"],
    "criteria": ["Vosk распознаёт заранее подготовленную контрольную фразу"],
    "constraints": ["Синтетическая запись", "Локальная обработка"],
    "block": ""
  },
  {
    "id": "hud-integration",
    "title": "Интегрировать HUD с ядром",
    "handler": "verify-hud",
    "depends": ["verify-text-core"],
    "criteria": ["PySide6 загружает QML", "Отображённое состояние совпадает с SQLite"],
    "constraints": ["Тест вне экрана", "База очереди открывается только на чтение"],
    "block": ""
  },
  {
    "id": "voice-whisper-piper",
    "title": "Проверить Whisper → Ollama → Piper на готовом WAV",
    "handler": "verify-voice-pipeline",
    "depends": ["verify-text-core", "voice-fixture"],
    "criteria": ["Whisper распознаёт русскую контрольную фразу", "Ollama отвечает локально", "Piper формирует ненулевой PCM16"],
    "constraints": ["Только синтетическая запись", "Без микрофона, воспроизведения и обращения к Gemini"],
    "block": ""
  },
  {
    "id": "hud-voice-controls",
    "title": "Проверить интерфейс голосового режима",
    "handler": "verify-hud",
    "depends": ["hud-integration", "voice-whisper-piper"],
    "criteria": ["QML запускается вне экрана", "Показываются состояние голоса, провайдер и история", "Присутствует управление микрофоном"],
    "constraints": ["В тесте микрофон не активируется", "База открывается на чтение"],
    "block": ""
  },
  {
    "id": "gemini-probe-diagnostics",
    "title": "Проверить локальный журнал попытки Gemini",
    "handler": "verify-gemini-log",
    "depends": ["research-foundation"],
    "criteria": ["Сверены модель, количество попыток, интервал и причина блокировки"],
    "constraints": ["SQLite только для чтения", "Без раскрытия ключа и запросов к Google"],
    "block": ""
  },
  {
    "id": "hud-audio-diagnostics",
    "title": "Проверить шкалу микрофона и кнопки диагностики HUD",
    "handler": "verify-hud",
    "depends": ["hud-voice-controls"],
    "criteria": ["Две кнопки доступны", "Имитированный уровень меняет шкалу QML"],
    "constraints": ["Внеэкранный запуск", "Микрофон и динамики в этом тесте не включаются"],
    "block": ""
  },
  {
    "id": "audio-output-smoke",
    "title": "Проверить воспроизведение на выбранном выходе",
    "handler": "verify-audio-output",
    "depends": ["hud-audio-diagnostics"],
    "criteria": ["Аудиодрайвер завершает короткое воспроизведение и возвращено имя устройства"],
    "constraints": ["Один тихий сигнал длительностью 300 мс", "Без микрофона и сетевых вызовов"],
    "block": ""
  },
  {
    "id": "gemini-network-layers",
    "title": "Проверить транспорт до Gemini из фонового процесса",
    "handler": "verify-gemini-network",
    "depends": ["gemini-probe-diagnostics"],
    "criteria": ["Раздельно записаны результаты DNS, TCP и TLS", "Проверены признаки прокси и VPN"],
    "constraints": ["Без ключа, HTTP и вызова модели", "Системные настройки только для чтения"],
    "block": ""
  },
  {
    "id": "hud-device-placement",
    "title": "Проверить размещение окна и переключатели аудиоустройств",
    "handler": "verify-hud",
    "depends": ["hud-audio-diagnostics"],
    "criteria": ["Первый запуск центрируется", "Окно возвращается из-за экрана", "Вход и выход выбираются раздельно"],
    "constraints": ["Внеэкранная проверка", "Без открытия микрофона и изменения настроек Windows"],
    "block": ""
  },
  {
    "id": "gemini-selected-route",
    "title": "Сопоставить работающий транспорт Gemini с маршрутом Windows",
    "handler": "verify-gemini-network",
    "depends": ["gemini-network-layers"],
    "criteria": ["Проверены WinHTTP и интерфейс маршрута фактического TCP-соединения", "Настройки не изменялись"],
    "constraints": ["Только DNS, TCP и TLS без HTTP, ключа и вызова модели"],
    "block": ""
  },
  {
    "id": "gemini-winhttp-proxy-api",
    "title": "Сверить WinHTTP через системный интерфейс Windows",
    "handler": "verify-gemini-network",
    "depends": ["gemini-selected-route"],
    "criteria": ["Тип прокси получен через WinHTTP API без разбора локализованного вывода"],
    "constraints": ["Локальные настройки только для чтения", "Без HTTP, ключа и вызова модели"],
    "block": ""
  },
  {
    "id": "hud-text-input",
    "title": "Проверить текстовый ввод HUD с локальной моделью",
    "handler": "verify-hud",
    "depends": ["hud-device-placement", "verify-text-core"],
    "criteria": ["Вопрос отправляется кнопкой HUD", "Ollama отвечает", "Ответ и команда отображаются"],
    "constraints": ["Внеэкранный запуск", "Без микрофона и Gemini"],
    "block": ""
  },
  {
    "id": "hud-live-dialogue",
    "title": "Проверить управление голосовым сеансом гарнитуры",
    "handler": "verify-hud",
    "depends": ["hud-voice-controls", "hud-device-placement"],
    "criteria": ["Только ручной старт", "До окончания ответа повторный захват запрещён", "Остановка и отключение гарнитуры отменяют следующий захват"],
    "constraints": ["Внеэкранная имитация событий", "Без открытия микрофона и Gemini"],
    "block": ""
  },
  {
    "id": "hud-gemini-free-tier-r2",
    "title": "Проверить управление подтверждением Gemini Free Tier",
    "handler": "verify-hud",
    "depends": ["hud-text-input", "gemini-winhttp-proxy-api"],
    "criteria": ["В HUD есть предупреждение об истечении", "Отображается причина перехода на Ollama", "Открывается диалог ручного подтверждения"],
    "constraints": ["Внеэкранная проверка с имитацией", "Без изменения реального профиля и обращения к Google"],
    "block": ""
  },
  {
    "id": "voice-whisper-vad-speed",
    "title": "Проверить Whisper с VAD, Ollama и скорость синтеза Piper",
    "handler": "verify-voice-pipeline",
    "depends": ["voice-whisper-piper"],
    "criteria": ["Русская фраза распознана", "Есть фазы распознавания и обработки", "Piper формирует PCM при скорости 1,15"],
    "constraints": ["Только WAV и локальные модели", "Без микрофона и облачных вызовов"],
    "block": ""
  },
  {
    "id": "hud-vad-context",
    "title": "Проверить контекст сеанса в голосовом HUD",
    "handler": "verify-hud",
    "depends": ["voice-whisper-vad-speed", "hud-live-dialogue"],
    "criteria": ["Ручной запуск включает VAD", "Ответ передаётся следующему ходу", "Остановка отменяет повторный захват"],
    "constraints": ["Без открытия микрофона", "Без Gemini"],
    "block": ""
  },
  {
    "id": "voice-stage-latencies",
    "title": "Измерить STT, модель и TTS отдельно",
    "handler": "verify-voice-pipeline",
    "depends": ["voice-whisper-vad-speed"],
    "criteria": ["Три положительных измерения на реальном локальном конвейере"],
    "constraints": ["Готовый WAV", "Без микрофона и Gemini"],
    "block": ""
  },
  {
    "id": "hud-voice-diagnostics-latency",
    "title": "Проверить шаги аудиодиагностики и показ задержек в HUD",
    "handler": "verify-hud",
    "depends": ["voice-stage-latencies", "hud-vad-context"],
    "criteria": ["Элементы диагностики загружены", "HUD отображает три реальных замера WAV"],
    "constraints": ["Внеэкранный запуск", "Без микрофона и Gemini"],
    "block": ""
  },
  {
    "id": "hud-desktop-shortcut",
    "title": "Проверить самостоятельный запуск из ярлыка Windows",
    "handler": "verify-hud",
    "depends": ["hud-voice-diagnostics-latency"],
    "criteria": ["Работает ярлык рабочего стола", "Консоль скрыта", "HUD в одном экземпляре", "Штатное завершение"],
    "constraints": ["Локальная проверка", "Без микрофона и Gemini"],
    "block": ""
  },
  {
    "id": "hud-stt-replay",
    "title": "Проверить прослушивание последней записи в HUD",
    "handler": "verify-hud",
    "depends": ["hud-voice-diagnostics-latency"],
    "criteria": ["Запись доступна только после включения", "Звук передаётся на выбранный выход", "Память очищается при отключении"],
    "constraints": ["Внеэкранный запуск", "Тестовый WAV", "Без микрофона и Gemini"],
    "block": ""
  },
  {
    "id": "voice-stt-conversion",
    "title": "Проверить локальный голосовой конвейер после изменений Whisper",
    "handler": "verify-voice-pipeline",
    "depends": ["voice-stage-latencies"],
    "criteria": ["Whisper распознал эталонную фразу", "Ollama и Piper завершили обработку"],
    "constraints": ["Готовый WAV", "Без микрофона и Gemini"],
    "block": ""
  },
  {
    "id": "whisper-model-comparison",
    "title": "Проверить сравнение Small и Medium на одинаковых русских записях",
    "handler": "verify-hud",
    "depends": ["voice-stt-conversion"],
    "criteria": ["Одинаковые записи, число ошибок, задержки и результат попытки на CUDA"],
    "constraints": ["Локальный отчёт синтетического теста", "Без микрофона и Gemini"],
    "block": ""
  },
  {
    "id": "whisper-cuda-comparison",
    "title": "Сопоставить результаты Small и Medium на совместимом GPU",
    "handler": "verify-hud",
    "depends": ["whisper-model-comparison"],
    "criteria": ["Три прохода на совпадающих русских записях", "Проверен локальный образец с микрофона", "В отчёте есть задержки и измерения VRAM"],
    "constraints": ["Локальный отчёт без аудио и расшифровки живого образца", "Без открытия микрофона и Gemini при рецензировании"],
    "block": ""
  },
  {
    "id": "g733-audio-rates",
    "title": "Проверить частоту, длительность и высоту сигнала в тракте Whisper и воспроизведения",
    "handler": "verify-hud",
    "depends": ["whisper-cuda-comparison"],
    "criteria": ["48 000 отсчётов за секунду преобразуются в 16 000 для Whisper", "Тон 440 Гц и длительность сохраняются при воспроизведении"],
    "constraints": ["Синтетический сигнал", "Без открытия микрофона и Gemini при рецензировании"],
    "block": ""
  },
  {
    "id": "g733-wasapi-callback",
    "title": "Проверить сборку аудиопакетов неблокирующего WASAPI на гарнитуре",
    "handler": "verify-hud",
    "depends": ["g733-audio-rates"],
    "criteria": ["Границы пакетов не меняют частоту, количество и порядок отсчётов"],
    "constraints": ["Синтетический сигнал", "Без открытия микрофона и Gemini при рецензировании"],
    "block": ""
  },
  {
    "id": "open-folder-tool",
    "title": "Проверить открытие стандартной папки Windows по голосовой команде",
    "handler": "verify-hud",
    "depends": ["g733-wasapi-callback"],
    "criteria": ["Whisper распознал команду из WAV", "Локальный инструмент подтвердил папку в Проводнике", "Piper сформировал ответ"],
    "constraints": ["Локальная проверка", "Без чтения файлов папки и облачных вызовов"],
    "block": ""
  },
  {
    "id": "open-folder-hud-routing",
    "title": "Принять проверку живой маршрутизации папок",
    "handler": "verify-hud",
    "depends": [
      "open-folder-tool"
    ],
    "criteria": [
      "Журнал подтверждает обе формулировки и локальный результат"
    ],
    "constraints": [
      "Только разрешённые локальные действия; без покупок и изменений MARK VII"
    ],
    "block": ""
  },
  {
    "id": "hud-state-core",
    "title": "HUD 2.0: ядро и состояния голосового конвейера",
    "handler": "verify-hud",
    "depends": [
      "hud-voice-diagnostics-latency"
    ],
    "criteria": [
      "Ядро меняет цвет по состоянию и реагирует на уровень микрофона",
      "Анимация спит в ожидании и при скрытом окне"
    ],
    "constraints": [
      "Только разрешённые локальные действия; без покупок и изменений MARK VII"
    ],
    "block": ""
  },
  {
    "id": "hud-layout-modes-r2",
    "title": "HUD 2.0: визуальный редизайн и два режима",
    "handler": "verify-hud",
    "depends": [
      "hud-state-core"
    ],
    "criteria": [
      "Центральное анимированное ядро, компактный режим и расширенные панели",
      "Снимки до и после в Windows и отдельная визуальная проверка Reviewer"
    ],
    "constraints": [
      "Только разрешённые локальные действия; без покупок и изменений MARK VII"
    ],
    "block": ""
  },
  {
    "id": "hud-diagnostics-panel",
    "title": "HUD 2.0: отдельная диагностика и журнал команд",
    "handler": "verify-hud",
    "depends": [
      "hud-layout-modes-r2"
    ],
    "criteria": [
      "Показаны состояния устройств, замеры и результаты последних действий"
    ],
    "constraints": [
      "Только разрешённые локальные действия; без покупок и изменений MARK VII"
    ],
    "block": ""
  },
  {
    "id": "hud-resource-metrics",
    "title": "HUD 2.0: CPU, GPU, RAM, VRAM и очередь",
    "handler": "verify-hud",
    "depends": [
      "hud-layout-modes-r2"
    ],
    "criteria": [
      "Локальные метрики Windows и NVIDIA видны в расширенном HUD; компактный режим и скрытие останавливают опрос",
      "Reviewer проверил реальные снимки, отказ NVIDIA и замер нагрузки"
    ],
    "constraints": [
      "Только разрешённые локальные действия; без покупок и изменений MARK VII"
    ],
    "block": ""
  },
  {
    "id": "hud-personalization",
    "title": "Настройки оформления и анимаций HUD",
    "handler": "verify-hud",
    "depends": [
      "hud-resource-metrics"
    ],
    "criteria": [
      "Пользователь может отключить анимации и сохранить вид"
    ],
    "constraints": [
      "Только разрешённые локальные действия; без покупок и изменений MARK VII"
    ],
    "block": ""
  },
  {
    "id": "voice-wake-word",
    "title": "Локальное пробуждение по обращению «Джарвис»",
    "handler": null,
    "depends": [
      "g733-wasapi-callback"
    ],
    "criteria": [
      "Явный режим ожидания; ложные активации измерены на гарнитуре"
    ],
    "constraints": [
      "Только разрешённые локальные действия; без покупок и изменений MARK VII"
    ],
    "block": "Требуется локальный детектор обращения."
  },
  {
    "id": "voice-barge-in",
    "title": "Проверить речевое прерывание на подключённой гарнитуре",
    "handler": null,
    "depends": [
      "voice-wake-word"
    ],
    "criteria": [
      "Реальная фраза останавливает озвучку; голос Piper не активирует микрофон"
    ],
    "constraints": [
      "Только разрешённые локальные действия; без покупок и изменений MARK VII"
    ],
    "block": "Требуется проверенный метод подавления самоперехвата."
  },
  {
    "id": "voice-russian-robustness",
    "title": "Улучшить русскую речь на шумных и разговорных примерах",
    "handler": null,
    "depends": [
      "g733-wasapi-callback"
    ],
    "criteria": [
      "Замеры точности, задержки и пауз на одинаковых локальных примерах"
    ],
    "constraints": [
      "Только разрешённые локальные действия; без покупок и изменений MARK VII"
    ],
    "block": "Требуется расширенный локальный набор с согласованными образцами."
  },
  {
    "id": "dialogue-memory-controls",
    "title": "Управление контекстом и памятью диалога в HUD",
    "handler": null,
    "depends": [
      "hud-text-input"
    ],
    "criteria": [
      "Память включается явно, удаляется пользователем и не уходит в облако без разрешения"
    ],
    "constraints": [
      "Только разрешённые локальные действия; без покупок и изменений MARK VII"
    ],
    "block": "Требуется интерфейс управления памятью."
  },
  {
    "id": "windows-text-files",
    "title": "Безопасные текстовые файловые команды Windows",
    "handler": "verify-hud",
    "depends": ["open-folder-hud-routing"],
    "criteria": ["В отдельной папке подтверждены создание, поиск, открытие, копирование и перемещение", "Конфликт имён и опасные пути блокируются"],
    "constraints": ["Локальные разрешённые корни; текстовый ввод; удаление и перезапись отключены"],
    "block": ""
  },
  {
    "id": "windows-custom-folders",
    "title": "Пользовательские разрешённые папки и локальный поиск",
    "handler": "verify-hud",
    "depends": [
      "windows-text-files"
    ],
    "criteria": [
      "Пути добавляются вручную; поиск ограничен выбранными папками"
    ],
    "constraints": [
      "Только разрешённые локальные действия; без покупок и изменений MARK VII"
    ],
    "block": ""
  },
  {
    "id": "windows-launch-apps-r2",
    "title": "Поиск и проверяемый запуск приложений Windows",
    "handler": "verify-hud",
    "depends": [
      "open-folder-hud-routing"
    ],
    "criteria": [
      "Локальный поиск в меню Пуск, точный каталог запуска и сквозной WAV на Windows",
      "Недоверенный текст и произвольные команды не запускают процессы"
    ],
    "constraints": [
      "Только разрешённые локальные действия; без покупок и изменений MARK VII"
    ],
    "block": ""
  },
  {
    "id": "windows-close-app-r2",
    "title": "Безопасное закрытие приложения",
    "handler": "verify-hud",
    "depends": [
      "windows-launch-apps-r2"
    ],
    "criteria": [
      "Выбор приложения, явное подтверждение и сохранение стандартного диалога несохранённых данных"
    ],
    "constraints": [
      "Локальные разрешённые действия. Без изменения MARK VII."
    ],
    "block": ""
  },
  {
    "id": "windows-apps-live-g733",
    "title": "Живая проверка голосовых команд приложений через гарнитуру",
    "handler": null,
    "depends": [
      "windows-launch-apps-r2"
    ],
    "criteria": [
      "Произнесённые пользователем фразы проходят HUD и проверку результата Windows"
    ],
    "constraints": [
      "Локальные разрешённые действия. Без изменения MARK VII."
    ],
    "block": "Голосовые проверки приостановлены. Выполняются только текстовые сценарии."
  },
  {
    "id": "windows-basic-window-controls",
    "title": "Обратимые действия с окном разрешённого приложения",
    "handler": "verify-hud",
    "depends": ["windows-launch-apps-r2"],
    "criteria": ["Подтверждены сворачивание, разворачивание, восстановление и фокус реального окна"],
    "constraints": ["Локальные разрешённые приложения, без завершения процессов"],
    "block": ""
  },
  {
    "id": "windows-window-audio-media",
    "title": "Окна Windows: активное окно, переключение, размер и полноэкранный режим",
    "handler": null,
    "depends": [
      "windows-basic-window-controls"
    ],
    "criteria": [
      "Сворачивание, разворачивание, перемещение и переключение проверяются по состоянию конкретного окна"
    ],
    "constraints": [
      "Только разрешённые локальные действия; без покупок и изменений MARK VII"
    ],
    "block": "Требуются разрешённые обработчики Windows."
  },
  {
    "id": "windows-audio-endpoint",
    "title": "Текстовые команды громкости и отключения звука",
    "handler": "verify-hud",
    "depends": ["windows-close-app-r2"],
    "criteria": ["Громкость и mute подтверждены Core Audio на отдельном выходе", "Исходное состояние восстановлено"],
    "constraints": ["Локальная проверка выхода Windows, без голосового теста"],
    "block": ""
  },
  {
    "id": "windows-system-audio",
    "title": "Приёмка смены устройства и команд медиасессии Windows",
    "handler": "verify-hud",
    "depends": [
      "windows-audio-endpoint"
    ],
    "criteria": [
      "Подтверждена громкость и состояние звука, устройство и действие медиасессии"
    ],
    "constraints": [
      "Локальные разрешённые действия. Без изменения MARK VII."
    ],
    "block": ""
  },
  {
    "id": "windows-file-confirmation",
    "title": "Файловые и системные действия с подтверждением",
    "handler": null,
    "depends": [
      "windows-custom-folders"
    ],
    "criteria": [
      "Опасные действия ждут отдельного подтверждения и проверяют цель"
    ],
    "constraints": [
      "Только разрешённые локальные действия; без покупок и изменений MARK VII"
    ],
    "block": "Требуется механизм подтверждения с ограниченной областью действия."
  },
  {
    "id": "multi-step-tools-r2",
    "title": "Проверяемый многошаговый план действий",
    "handler": "verify-hud",
    "depends": [
      "windows-launch-apps-r2",
      "windows-basic-window-controls",
      "windows-system-audio",
      "windows-text-files"
    ],
    "criteria": [
      "Проверка разрешений до запуска, журнал каждого шага и остановка при ошибке",
      "Три реальных сценария HUD: успех, ошибка и отказ в разрешении"
    ],
    "constraints": [
      "Только разрешённые локальные действия; без покупок и изменений MARK VII"
    ],
    "block": ""
  },
  {
    "id": "text-plan-inspection",
    "title": "Проверка истории прерванного текстового плана",
    "handler": "verify-hud",
    "depends": ["multi-step-tools-r2"],
    "criteria": ["Новый процесс видит подтверждённые и неопределённые шаги без повторного запуска"],
    "constraints": ["Локальная SQLite и изолированные тестовые файлы"],
    "block": ""
  },
  {
    "id": "text-copy-recovery",
    "title": "Восстановление текстового плана после копирования",
    "handler": "verify-hud",
    "depends": ["text-plan-inspection"],
    "criteria": ["Готовая копия подтверждается без повтора", "Неоднозначный результат ждёт решения пользователя"],
    "constraints": ["Локальные тестовые файлы, без автоматического выполнения оставшихся шагов"],
    "block": ""
  },
  {
    "id": "text-plan-resume",
    "title": "Явное продолжение восстановленного текстового плана",
    "handler": "verify-hud",
    "depends": ["text-copy-recovery"],
    "criteria": ["Оставшиеся шаги запускаются по номеру плана", "Изменение копии и повторный запрос останавливают выполнение"],
    "constraints": ["Локальные текстовые команды и отдельные тестовые файлы"],
    "block": ""
  },
  {
    "id": "text-move-recovery",
    "title": "Восстановление текстового плана после перемещения файла",
    "handler": "verify-hud",
    "depends": ["text-plan-resume"],
    "criteria": ["Подтверждённое перемещение не повторяется", "Возвращение исходного файла блокирует продолжение"],
    "constraints": ["Локальные текстовые команды и изолированные тестовые файлы"],
    "block": ""
  },
  {
    "id": "text-plan-cancellation",
    "title": "Безопасная отмена оставшихся шагов текстового плана",
    "handler": "verify-hud",
    "depends": ["text-move-recovery"],
    "criteria": ["Подтверждённые операции сохранены", "Ожидающие шаги отменены, неопределённые результаты помечены"],
    "constraints": ["Локальные текстовые команды без отката файловых операций"],
    "block": ""
  },
  {
    "id": "text-plan-list",
    "title": "Список последних и незавершённых текстовых планов",
    "handler": "verify-hud",
    "depends": ["text-plan-cancellation"],
    "criteria": ["Текстовый список показывает номера и состояние", "Фильтр незавершённых проверен, журнал читается без записи"],
    "constraints": ["Локальные текстовые команды и SQLite только для чтения"],
    "block": ""
  },
  {
    "id": "autonomous-release-recovery",
    "title": "Восстановление разработки и откат выпуска",
    "handler": null,
    "depends": [
      "multi-step-tools-r2"
    ],
    "criteria": [
      "Фактические задачи, проверки и изменения связаны с Git; сбой и откат проверены"
    ],
    "constraints": [
      "Только разрешённые локальные действия; без покупок и изменений MARK VII"
    ],
    "block": "Требуется проверенный контур разработки и восстановления."
  },
  {
    "id": "silero-safe-runtime",
    "title": "Подключить проверенный русский движок Silero",
    "handler": null,
    "depends": [],
    "criteria": ["Синтез выполняется локально из проверенного артефакта"],
    "constraints": ["Без выполнения кода из неподтверждённых сериализованных пакетов", "Без записи в MARK VII"],
    "block": "Для доступных официальных моделей требуется проверенный формат и способ загрузки. Локальный Piper остаётся доступен."
  },
  {
    "id": "live-voice",
    "title": "Проверить локальное распознавание речи с гарнитурой",
    "handler": "verify-mic",
    "depends": ["voice-fixture"],
    "criteria": ["Обнаружен микрофон гарнитуры", "Получен аудиосигнал", "Vosk распознал речь"],
    "constraints": ["Только вход гарнитуры", "Четыре секунды на пробу", "Без сохранения записи или распознанного текста"],
    "block": ""
  }
]
```
