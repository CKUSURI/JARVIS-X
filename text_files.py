"""Restricted text file commands for Windows known folders."""
import base64
from contextlib import closing
import hashlib
import os
from pathlib import Path, PureWindowsPath
import re
import sqlite3
import stat
import subprocess
import tempfile

from folder_tools import ADDRESS, ALIASES, COMMAND, known_folder, reveal_folder


ROOTS = {name: key for name, key in ALIASES.items() if not name.startswith("папку")}
TEXT_EXTENSIONS = {".txt", ".log", ".md", ".csv", ".json"}
MAX_BYTES = 32 * 1024 * 1024
MAX_SEARCH = 2500
REPARSE = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
FOLDER_ALIASES = Path(__file__).resolve().parent / "state" / "folder-aliases.sqlite3"
is_reserved = getattr(os.path, "isreserved", None)


def safe_component(component):
    reserved = is_reserved(component) if is_reserved else PureWindowsPath(component).is_reserved()
    return (component not in ("", ".", "..") and component == component.rstrip(" .")
            and not reserved
            and not re.search(r'[<>:"|?*/\\\x00-\x1f]', component))


def linked(path):
    info = path.lstat()
    return stat.S_ISLNK(info.st_mode) or bool(getattr(info, "st_file_attributes", 0) & REPARSE)


def registered_folder(name):
    if not FOLDER_ALIASES.is_file():
        return None
    with closing(sqlite3.connect(FOLDER_ALIASES.resolve().as_uri() + "?mode=ro", uri=True, timeout=0.1)) as db:
        row = db.execute("SELECT path, device, inode FROM aliases WHERE name=?", (name,)).fetchone()
    if not row:
        return None
    directory, _ = scoped_path(row[0], allow_aliases=False)
    identity = directory.stat()
    if not directory.is_dir() or (str(identity.st_dev), str(identity.st_ino)) != row[1:]:
        raise ValueError("Сохранённая папка изменилась. Выберите другой псевдоним или стандартный путь.")
    return directory


def open_verified_folder(directory, *, preview):
    result = {"source": "windows", "action": "open_folder"}
    if preview:
        return {**result, "status": "ready", "paths": [str(directory)]}
    verified = reveal_folder(directory)
    return {**result, "status": "ok" if verified else "unconfirmed",
            "answer": f"Проводник открыл папку «{directory.name}»." if verified
            else "Проводник не подтвердил открытие папки."}


def open_saved_folder_from_text(text, *, preview=False):
    phrase = ADDRESS.sub("", text.strip().casefold().rstrip(".!?"), count=1)
    match = COMMAND.fullmatch(phrase)
    if not match or not (match[2] or "").startswith("папку "):
        return None
    name = match[2].removeprefix("папку ").strip('«»"')
    if match[2] in ALIASES or name in ALIASES or not re.fullmatch(r"[а-яёa-z0-9][а-яёa-z0-9 _-]{0,39}", name):
        return None
    result = {"source": "windows", "action": "open_folder"}
    try:
        directory = registered_folder(name)
        return open_verified_folder(directory, preview=preview) if directory is not None else None
    except ValueError as error:
        return {**result, "status": "clarify", "answer": str(error)}
    except (OSError, sqlite3.Error, subprocess.SubprocessError):
        return {**result, "status": "unavailable", "answer": "Сохранённая папка недоступна."}


def register_folder(path, name):
    key = name.casefold()
    if key in ROOTS or not re.fullmatch(r"[а-яёa-z0-9][а-яёa-z0-9 _-]{0,39}", key) or name != name.strip():
        raise ValueError("Выберите отдельное имя папки длиной до 40 символов.")
    directory, _ = scoped_path(path, allow_aliases=False)
    if not directory.is_dir():
        raise FileNotFoundError()
    identity = directory.stat()
    if not identity.st_ino:
        raise ValueError("Windows не предоставила идентификатор папки.")
    FOLDER_ALIASES.parent.mkdir(exist_ok=True)
    with closing(sqlite3.connect(FOLDER_ALIASES, timeout=0.2)) as db, db:
        db.execute("""CREATE TABLE IF NOT EXISTS aliases
                   (name TEXT PRIMARY KEY, label TEXT, path TEXT, device TEXT, inode TEXT)""")
        try:
            db.execute("INSERT INTO aliases VALUES (?,?,?,?,?)",
                       (key, name, path, str(identity.st_dev), str(identity.st_ino)))
        except sqlite3.IntegrityError:
            raise FileExistsError() from None
    return registered_folder(key) == directory


def scoped_path(text, *, allow_aliases=True):
    parts = text.replace("\\", "/").split("/")
    if not all(map(safe_component, parts)):
        raise ValueError("Начните путь с разрешённой папки, например Документы/отчёт.txt.")
    name = parts[0].casefold()
    root = (known_folder(ROOTS[name]).resolve(strict=True) if name in ROOTS
            else registered_folder(name) if allow_aliases else None)
    if root is None:
        raise ValueError("Начните путь со стандартной папки или её сохранённого псевдонима.")
    if not root.is_dir() or root == root.parent or str(root).startswith("\\\\"):
        raise ValueError("Эта папка находится вне разрешённой локальной области.")
    protected = [Path(os.environ.get(key, default)).resolve() for key, default in (
        ("SystemRoot", r"C:\Windows"), ("ProgramFiles", r"C:\Program Files"),
        ("ProgramFiles(x86)", r"C:\Program Files (x86)"),
    )]
    profile = Path(os.environ.get("USERPROFILE", str(Path.home()))).resolve()
    protected.extend((profile / "Desktop/bat/jarvis", profile / "AppData"))
    path = root
    for part in parts[1:]:
        path /= part
        try:
            if linked(path):
                raise ValueError("Пути через ссылки и точки перенаправления запрещены.")
        except FileNotFoundError:
            pass
    if any(path.is_relative_to(folder) or (root.is_relative_to(folder)) for folder in protected):
        raise ValueError("Этот путь защищён.")
    return path, root


def search(term, folder):
    if not safe_component(term):
        raise ValueError("Введите имя файла или часть имени без пути и шаблонов.")
    results = []
    scanned = 0
    limited = False

    def incomplete(_error):
        nonlocal limited
        limited = True

    for directory, subfolders, files in os.walk(folder, followlinks=False, onerror=incomplete):
        scanned += 1
        if scanned >= MAX_SEARCH:
            limited = True
            break
        allowed = []
        for name in sorted(subfolders):
            child = Path(directory) / name
            if name.casefold() == "jarvis" and Path(directory).name.casefold() == "bat":
                continue
            if not linked(child):
                allowed.append(name)
        subfolders[:] = allowed
        for name in sorted(files):
            scanned += 1
            path = Path(directory) / name
            if term.casefold() in name.casefold() and not linked(path) and path.is_file():
                results.append(path.relative_to(folder).as_posix())
            if scanned >= MAX_SEARCH or len(results) >= 8:
                limited = True
                break
        if limited:
            break
    return results, limited


def fingerprint(path):
    if not path.is_file() or path.stat().st_size > MAX_BYTES:
        raise ValueError("Нужен обычный файл размером до 32 МиБ.")
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(1024 * 1024):
            digest.update(chunk)
    return digest.digest()


def transfer(source, destination, move, before_publish=None):
    if not destination.parent.is_dir():
        raise ValueError("Сначала создайте папку назначения.")
    before = fingerprint(source)
    if move:
        if os.name != "nt":
            raise OSError("Перемещение ожидает Windows")
        # Windows rename is atomic on the same volume and rejects an existing destination.
        if before_publish is not None:
            identity = source.stat()
            before_publish(source, destination, before.hex(), identity.st_dev, identity.st_ino)
        source.rename(destination)
        return not source.exists() and fingerprint(destination) == before
    with tempfile.NamedTemporaryFile(dir=destination.parent, prefix=".jarvis-copy-", delete=False) as copy:
        temporary = Path(copy.name)
    try:
        with source.open("rb") as original, temporary.open("wb") as copy:
            data = original.read(MAX_BYTES + 1)
            if len(data) > MAX_BYTES:
                raise ValueError("Исходный файл превышает 32 МиБ.")
            copy.write(data)
        if fingerprint(temporary) != before:
            return False
        if before_publish is not None:
            identity = temporary.stat()
            before_publish(source, destination, before.hex(), identity.st_dev, identity.st_ino)
        if os.name == "nt":
            temporary.rename(destination)
        else:
            os.link(temporary, destination)
        return fingerprint(destination) == before
    finally:
        temporary.unlink(missing_ok=True)


def open_in_notepad(path):
    executable = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    result = subprocess.run(
        [str(executable), "-NoProfile", "-NonInteractive", "-File", str(Path(__file__).with_name("verify-open-text.ps1"))],
        input=base64.b64encode(str(path).encode("utf-8")) + b"\n", capture_output=True,
        timeout=13, creationflags=subprocess.CREATE_NO_WINDOW,
    )
    return result.returncode == 0


def voice_file_from_text(text, *, preview=False):
    phrase = ADDRESS.sub("", text.strip().casefold().rstrip(".!?"), count=1)
    change = re.match(r"^(создай|скопируй|перемести|удали|перезапиши|запомни|добавь) (?:файл(?:ы)?|папк[уи])\b", phrase)
    if change:
        answer = ("Удаление и перезапись файлов требуют отдельного безопасного подтверждения."
                  if change[1] in ("удали", "перезапиши") else "Для изменения файлов и папок используйте текстовое поле HUD.")
        return {"source": "windows", "action": "file_change", "status": "blocked", "answer": answer}
    match = re.fullmatch(r"(найди|поищи|открой) файл(?: (.*))?", phrase)
    if not match:
        return None
    opening = match[1] == "открой"
    result = {"source": "windows", "action": "open_file" if opening else "find_file"}
    target = re.fullmatch(r"(.+) в папке (.+)", match[2] or "")
    if not target or not all(map(safe_component, target.groups())):
        return {**result, "status": "clarify", "answer": "Назовите имя файла и папку. Например: найди файл отчёт в папке Проект."}
    name, folder = target.groups()
    if not opening:
        return files_from_text(f'Найди файл "{name}" в "{folder}"', preview=preview)
    try:
        directory, _ = scoped_path(folder)
        found, limited = search(name, directory)
        if limited or len(found) > 1:
            return {**result, "status": "clarify", "answer": "Нужен более точный поиск. Укажите полное имя файла или откройте его по пути в текстовом HUD."}
        if not found:
            return {**result, "status": "missing", "answer": "Совпадений нет."}
        return files_from_text(f'Открой файл "{folder}/{found[0]}"', preview=preview)
    except ValueError as error:
        return {**result, "status": "clarify", "answer": str(error)}
    except (OSError, sqlite3.Error):
        return {**result, "status": "unavailable", "answer": "Папка или файл недоступны."}


def files_from_text(text, *, preview=False, before_publish=None):
    phrase = text.strip()
    # Strip the call sign without changing the user-supplied filename.
    address = ADDRESS.match(phrase.casefold())
    if address:
        phrase = phrase[address.end():]
    if re.fullmatch(r"покажи сохран[её]нные папки[.!?]?", phrase, re.IGNORECASE):
        base = {"source": "windows", "action": "list_folders"}
        if preview:
            return {**base, "status": "ready"}
        try:
            rows = []
            if FOLDER_ALIASES.is_file():
                with closing(sqlite3.connect(FOLDER_ALIASES.resolve().as_uri() + "?mode=ro", uri=True, timeout=0.1)) as db:
                    rows = db.execute("SELECT label,path FROM aliases ORDER BY name LIMIT 25").fetchall()
            return {**base, "status": "ok",
                    "answer": "\n".join(f"{label} → {path}" for label, path in rows) or "Сохранённых папок пока нет."}
        except sqlite3.Error:
            return {**base, "status": "unavailable", "answer": "Список сохранённых папок недоступен."}
    add = re.fullmatch(r'(?:запомни|добавь) папку "([^"]+)" как "([^"]+)"', phrase, re.IGNORECASE)
    if add:
        base = {"source": "windows", "action": "register_folder"}
        if preview:
            return {**base, "status": "blocked", "answer": "Сохраните псевдоним отдельной текстовой командой."}
        try:
            verified = register_folder(*add.groups())
            return {**base, "status": "ok" if verified else "unconfirmed",
                    "answer": f"Сохранено имя папки «{add[2]}»." if verified else "Не удалось подтвердить сохранение папки."}
        except FileExistsError:
            return {**base, "status": "conflict", "answer": "Это имя папки уже используется."}
        except ValueError as error:
            return {**base, "status": "clarify", "answer": str(error)}
        except (OSError, sqlite3.Error):
            return {**base, "status": "unavailable", "answer": "Папка или список псевдонимов недоступны."}
    match = re.fullmatch(r"(найди|открой|создай|скопируй|перемести|удали|перезапиши) (файл|папку)(?: (.*))?", phrase, re.IGNORECASE)
    if not match:
        return None
    verb, kind = (value.casefold() for value in match.groups()[:2])
    arguments = match[3] or ""
    # The existing folder router owns ordinary names such as «папку с фотографиями».
    if verb == "открой" and kind == "папку" and not arguments.startswith('"'):
        return None
    action = {"найди": "find_file", "открой": "open_file", "создай": "create_file" if kind == "файл" else "create_folder",
              "скопируй": "copy_file", "перемести": "move_file", "удали": "delete_file", "перезапиши": "overwrite_file"}[verb]
    if verb == "открой" and kind == "папку":
        action = "open_folder"
    result = {"source": "windows", "action": action}
    if verb in ("удали", "перезапиши"):
        return {**result, "status": "blocked", "answer": "Удаление и перезапись требуют отдельного безопасного подтверждения."}
    quoted = re.fullmatch(r'"([^"]+)"(?: (в|->) "([^"]+)")?', arguments, re.IGNORECASE)
    try:
        if not quoted:
            raise ValueError('Укажите путь в кавычках, например «Открой файл "Документы/отчёт.txt"».')
        first, separator, second = quoted.groups()
        if verb == "найди":
            if separator is None or separator.casefold() != "в" or second is None:
                raise ValueError('После имени укажите папку: «Найди файл "отчёт" в "Документы"».')
            directory, _ = scoped_path(second)
            if not safe_component(first):
                raise ValueError("Введите имя файла без пути и шаблонов.")
            if preview:
                return {**result, "status": "ready", "paths": [str(directory)]}
            if not directory.is_dir():
                raise FileNotFoundError()
            found, limited = search(first, directory)
            answer = "Найдено: " + ", ".join(found) if found else "Совпадений нет."
            if limited:
                answer += " Достигнут лимит поиска."
            return {**result, "status": "ok" if found else "missing", "answer": answer}
        source, root = scoped_path(first)
        if action == "open_folder":
            if second is not None or not source.is_dir():
                raise ValueError("Укажите одну существующую папку.")
            return open_verified_folder(source, preview=preview)
        if source == root:
            raise ValueError("Укажите файл или вложенную папку, а не корень.")
        if verb in ("скопируй", "перемести"):
            if kind != "файл" or second is None:
                raise ValueError('Укажите два пути: «Скопируй файл "Документы/a.txt" в "Загрузки/a.txt"».')
            destination, destination_root = scoped_path(second)
            if destination == destination_root:
                raise ValueError("Укажите файл назначения.")
            if preview:
                return {**result, "status": "ready", "paths": [str(source), str(destination)]}
            if destination.exists():
                raise FileExistsError()
            verified = transfer(source, destination, verb == "перемести", before_publish)
        elif second is not None:
            raise ValueError("Для этой команды нужен один путь.")
        elif verb == "создай":
            if kind == "файл" and source.suffix.casefold() not in TEXT_EXTENSIONS:
                raise ValueError("Создание доступно для текстовых файлов с известным расширением.")
            if preview:
                return {**result, "status": "ready", "paths": [str(source)]}
            if kind == "папку":
                source.mkdir()
                verified = source.is_dir()
            else:
                with source.open("xb"):
                    pass
                verified = source.is_file() and source.stat().st_size == 0
        else:
            if source.suffix.casefold() not in TEXT_EXTENSIONS:
                raise ValueError("Открытие доступно для текстовых форматов в Блокноте.")
            if preview:
                return {**result, "status": "ready", "paths": [str(source)]}
            if not source.is_file():
                raise FileNotFoundError()
            verified = open_in_notepad(source)
        name = destination.name if verb in ("скопируй", "перемести") else source.name
        return {**result, "status": "ok" if verified else "unconfirmed",
                "answer": f"Проверено: {name}." if verified else "Windows не подтвердила ожидаемый результат."}
    except FileExistsError:
        return {**result, "status": "conflict", "answer": "Объект уже существует. Выберите другое имя."}
    except FileNotFoundError:
        return {**result, "status": "missing", "answer": "Файл или папка не найдены."}
    except ValueError as error:
        return {**result, "status": "clarify", "answer": str(error)}
    except (OSError, sqlite3.Error, subprocess.SubprocessError):
        return {**result, "status": "unavailable", "answer": "Операция недоступна. Проверьте путь и права доступа."}
