#!/usr/bin/env python3
"""
ag_elig_patch — минимальный патчер Antigravity.

Делает РОВНО одно: переименовывает строку `ineligible` -> `inexigible`
(одинаковая длина, 10 байт, значит смещения/релокации не сдвигаются и откат
побайтно точный) в нативных бинарниках Antigravity: CLI `agy` и
`language_server` (IDE/Desktop, новая архитектура 2.4+).

Запись атомарная: временный файл рядом + os.replace, поэтому даже сбой
посреди записи оставит либо старый, либо новый файл, но не обрезанный.
На Linux переименование поверх работает и для запущенного бинарника — патч
подхватится при следующем запуске, так что после патча клиент надо перезапустить.
На Windows запущенный .exe нельзя перезаписать, но можно переименовать: старый
файл откладывается как *.agold, новый встаёт на его место (старый удаляется,
если не занят, иначе — при следующем запуске скрипта).

Использование:
    python3 -I ag_elig_patch.py --status [ПУТЬ ...]   # только показать, ничего не менять
    python3 -I ag_elig_patch.py            [ПУТЬ ...]   # пропатчить
    python3 -I ag_elig_patch.py --revert   [ПУТЬ ...]   # вернуть как было

Без ПУТЬ скрипт сам ищет стандартные места. Можно указать пути вручную
(файл или папку установки — папка сканируется на известные имена).
"""
import os
import sys
import mmap
import shutil
from pathlib import Path

OLD = b"ineligible"
NEW = b"inexigible"
assert len(OLD) == len(NEW)

MAGICS = (b"\x7fELF", b"MZ", b"\xcf\xfa\xed\xfe", b"\xca\xfe\xba\xbe",
          b"\xce\xfa\xed\xfe", b"\xfe\xed\xfa\xcf", b"\xfe\xed\xfa\xce")

HOME = Path.home()
IS_WIN = os.name == "nt"
SKIP_SUFFIX = (".agtmp", ".agold", ".log")

# Windows-консоль (cp1251/cp866) не всегда умеет юникод — не падаем на print.
for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

# Явные кандидаты. Несуществующие отсеются.
EXPLICIT = [
    HOME / ".local/bin/agy",
    HOME / ".gemini/bin/agy",
    HOME / "Downloads/Antigravity/Antigravity-x64/resources/bin/language_server",
]
if IS_WIN:
    EXPLICIT += [
        HOME / ".local/bin/agy.exe",
        HOME / ".gemini/bin/agy.exe",
        HOME / "AppData/Local/agy/bin/agy.exe",
    ]
    _la = os.environ.get("LOCALAPPDATA")
    if _la:
        EXPLICIT += [Path(_la) / "agy" / "bin" / "agy.exe"]

# Папки установки, где ищем agy и resources/bin/language_server*.
INSTALL_DIRS = [
    HOME / "Downloads/Antigravity/Antigravity-x64",
    Path("/opt/Antigravity"),
    Path("/opt/antigravity"),
    HOME / ".local/share/antigravity",
]
if IS_WIN:
    for _env in ("LOCALAPPDATA", "ProgramFiles", "ProgramFiles(x86)"):
        _v = os.environ.get(_env)
        if not _v:
            continue
        _b = Path(_v)
        INSTALL_DIRS += [_b / "agy" / "bin", _b / "agy",
                         _b / "Programs" / "Antigravity", _b / "Antigravity",
                         _b / "Programs" / "antigravity"]


def looks_native(path: Path) -> bool:
    try:
        with open(path, "rb") as f:
            head = f.read(4)
    except OSError:
        return False
    return any(head.startswith(m) for m in MAGICS)


def discover():
    found = []
    seen = set()

    def add(p: Path):
        try:
            rp = p.resolve()
        except OSError:
            return
        if rp in seen or not rp.is_file():
            return
        seen.add(rp)
        found.append(rp)

    for p in EXPLICIT:
        if p.exists():
            add(p)
    # agy из PATH (на Windows — agy.exe через PATHEXT)
    w = shutil.which("agy")
    if w:
        add(Path(w))
    for d in INSTALL_DIRS:
        if not d.is_dir():
            continue
        for name in ("agy", "agy.exe"):
            if (d / name).exists():
                add(d / name)
        rbin = d / "resources" / "bin"
        if rbin.is_dir():
            for entry in rbin.iterdir():
                if entry.name.startswith("language_server") and entry.is_file() \
                        and not entry.name.endswith(SKIP_SUFFIX):
                    add(entry)
    return found


def expand_arg(arg: str):
    p = Path(arg).expanduser()
    if p.is_file():
        return [p.resolve()]
    out = []
    if p.is_dir():
        for name in ("agy", "agy.exe"):
            if (p / name).is_file():
                out.append((p / name).resolve())
        rbin = p / "resources" / "bin"
        if rbin.is_dir():
            for entry in rbin.iterdir():
                if entry.name.startswith("language_server") and entry.is_file() \
                        and not entry.name.endswith(SKIP_SUFFIX):
                    out.append(entry.resolve())
    return out


def count(path: Path, needle: bytes) -> int:
    n = 0
    with open(path, "rb") as f:
        with mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as mm:
            i = mm.find(needle)
            while i != -1:
                n += 1
                i = mm.find(needle, i + len(needle))
    return n


def replace_file(tmp: Path, path: Path):
    try:
        os.replace(tmp, path)
        return
    except PermissionError:
        if not IS_WIN:
            raise
    # Windows: запущенный exe не перезаписать, но можно переименовать.
    old = path.with_name(path.name + ".agold")
    try:
        old.unlink()
    except OSError:
        pass
    os.replace(path, old)
    try:
        os.replace(tmp, path)
    except BaseException:
        os.replace(old, path)  # вернуть оригинал
        raise
    try:
        old.unlink()
    except OSError:
        pass  # ещё занят — удалим при следующем запуске


def cleanup_stale(path: Path):
    old = path.with_name(path.name + ".agold")
    if old.exists():
        try:
            old.unlink()
        except OSError:
            pass


def atomic_rewrite(path: Path, src: bytes, dst: bytes) -> int:
    data = path.read_bytes()
    replaced = data.count(src)
    if replaced == 0:
        return 0
    data = data.replace(src, dst)
    tmp = path.with_name(path.name + f".{os.getpid()}.agtmp")
    try:
        with open(tmp, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, path.stat().st_mode)
        replace_file(tmp, path)
    except BaseException:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise
    return replaced


def short(path: Path) -> str:
    try:
        return "~/" + str(path.relative_to(HOME))
    except ValueError:
        return str(path)


def main(argv):
    mode = "patch"
    paths_args = []
    for a in argv:
        if a in ("--status", "-s"):
            mode = "status"
        elif a in ("--revert", "-r"):
            mode = "revert"
        elif a in ("--help", "-h"):
            print(__doc__)
            return 0
        else:
            paths_args.append(a)

    if paths_args:
        targets = []
        seen = set()
        for a in paths_args:
            for t in expand_arg(a):
                if t not in seen:
                    seen.add(t)
                    targets.append(t)
    else:
        targets = discover()

    if not targets:
        print("Цели не найдены. Укажите путь к agy или к папке установки.")
        if not paths_args:
            print(f"ОС: {os.name}, HOME: {HOME}, LOCALAPPDATA: {os.environ.get('LOCALAPPDATA')}")
            print("Проверялись:")
            for p in EXPLICIT + INSTALL_DIRS:
                print(f"  {'есть ' if p.exists() else 'нет  '} {p}")
        else:
            for a in paths_args:
                print(f"  аргумент {a!r}: {'существует' if Path(a).expanduser().exists() else 'не существует'}")
        return 1

    src, dst = (NEW, OLD) if mode == "revert" else (OLD, NEW)
    any_change = False

    for t in targets:
        cleanup_stale(t)
        if not looks_native(t):
            print(f"[skip] {short(t)}: не нативный бинарник")
            continue
        has_old = count(t, OLD) > 0
        has_new = count(t, NEW) > 0
        if not has_old and not has_new:
            print(f"[skip] {short(t)}: сигнатура не найдена (чужой/новый бинарник)")
            continue

        state = "ПРОПАТЧЕН" if (has_new and not has_old) else \
                "чистый" if (has_old and not has_new) else "смешанный"

        if mode == "status":
            print(f"[stat] {short(t)}: {state} (ineligible={count(t, OLD)}, inexigible={count(t, NEW)})")
            continue

        want_patched = (mode == "patch")
        if (mode == "patch" and not has_old) or (mode == "revert" and not has_new):
            print(f"[ok]   {short(t)}: уже {'пропатчен' if want_patched else 'чистый'}, пропуск")
            continue

        n = atomic_rewrite(t, src, dst)
        any_change = True
        verb = "пропатчен" if mode == "patch" else "возвращён"
        print(f"[DONE] {short(t)}: {verb}, заменено {n}")

    if any_change:
        print("\nГотово. Перезапустите Antigravity / agy, чтобы изменения вступили в силу.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
