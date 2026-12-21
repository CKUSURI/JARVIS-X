## Сверка через GitHub с доступом из Codex

2 декабря 2026 г. файлы прочитаны через подключение GitHub в текущем чате. Этот раздел сохраняет результаты проверки для фонового процесса, у которого отдельный сетевой доступ.

- AstraPlugins — комплект плагинов для Astra от Minice. Файл лицензий относит SDK, макросы и примеры к MPL-2.0, основной код CLI — к GPL-3.0-or-later. Файл на момент проверки имел Git blob `23759103a1fd6fa7a39c309ebaf94ed86eaf8c77`. [LICENSE AstraPlugins](https://github.com/mihailinl/AstraPlugins/blob/master/LICENSE)
- Vesper от Awakelol — текст лицензии MIT и имя Awakelol подтверждены на коммите `314cb18021187833e2c3ef283a0a9c4e2d030c45`. Git blob `7bc03d1575d45254abfe4e9c619883c8471151f2`. [LICENSE Vesper](https://github.com/Awakelol/vesper-assistant/blob/314cb18021187833e2c3ef283a0a9c4e2d030c45/LICENSE)
- На том же коммите прочитаны заголовки и первые строки файлов конфигурации, голосового цикла и синтеза. Слой синтеза объединяет Piper, Kokoro, Cartesia и Windows SAPI. [Конфигурация](https://github.com/Awakelol/vesper-assistant/blob/314cb18021187833e2c3ef283a0a9c4e2d030c45/vesper/config.py), [голосовой цикл](https://github.com/Awakelol/vesper-assistant/blob/314cb18021187833e2c3ef283a0a9c4e2d030c45/vesper/listen.py), [синтез речи](https://github.com/Awakelol/vesper-assistant/blob/314cb18021187833e2c3ef283a0a9c4e2d030c45/vesper/tts.py)

Сверка подтверждает содержание опубликованных файлов. Мастер-план позднее уточнил идентификаторы Stella и Vesper. Публичный исходный код ядра Astra остаётся неподтверждённым.
