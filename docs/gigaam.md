# Сравнение русского распознавания на локальном WAV

В отдельном окружении Python 3.12 с зависимостями JARVIS-X и NumPy
установите `python -m pip install -r requirements-gigaam.txt`.
Подготовьте доверенную локальную распакованную модель GigaAM v4 RU/EN
`sherpa-onnx-nemo-transducer-punct-giga-am-v4-ru-en-2026-11-28.tar.bz2`.
SHA-256 архива по реестру localdive —
`e4221f872c942dd8b552df3c855eb7a7a01ab11893a0aceae7578bef2b5b2b23`.
Сверьте перед распаковкой. Файлы encoder.int8.onnx, decoder.onnx,
joiner.onnx и tokens.txt должны лежать прямо в указанном каталоге.
Используйте абсолютный путь на локальном диске без ссылок и сетевых дисков.
Загрузки весов из программы нет.

```powershell
python voice_runtime.py --wav sample.wav --stt-only --gigaam C:\Models\GigaAM
python voice_runtime.py --wav sample.wav --stt-only
```

Используйте собственный или разрешённый короткий WAV (моно PCM16, 8–192 кГц,
до 30 секунд и 6 МиБ). Первая команда пробует CPU GigaAM в дочернем процессе
с таймаутом 15 секунд. Проверьте событие stt_backend. При отсутствии модели,
ошибке, превышении лимита длительности или пустом результате событие stt_fallback
означает переход к обычному локальному Whisper с его собственными таймаутами.
Для этого и второй команды нужны JARVIS_WHISPER_PYTHON и JARVIS_WHISPER_MODEL.
Результат Whisper нельзя учитывать как результат GigaAM. Сравните ошибки слов
и значение latency для stt на одних и тех же фразах. Подсказка Whisper и его VAD
не применяются к GigaAM. Текст виден в stdout, не публикуйте вывод.
Нет вызова respond, микрофона, озвучки или выполнения команд из текста.

Самостоятельная реализация по конфигурации [localdive (Apache-2.0)](https://github.com/EschatiaLabs/localdive/blob/06b0ed26c30a3169b5edf0b869c93b0cec32cb4a/src/localdive/voice/stt.py#L80-L90)
и [реестру моделей](https://github.com/EschatiaLabs/localdive/blob/06b0ed26c30a3169b5edf0b869c93b0cec32cb4a/src/localdive/voice/models.py#L72-L83).
[Sherpa ONNX](https://github.com/k2-fsa/sherpa-onnx/blob/v2.0.4/LICENSE) — Apache-2.0,
[GigaAM](https://github.com/salute-developers/GigaAM/blob/main/LICENSE) — MIT.
Реестр указывает MIT для модели. Перед распространением отдельно проверьте
условия конкретного архива и данных. Веса и записи в проект не входят.
