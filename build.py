"""Сборка «Вахты».

    env\\Scripts\\python.exe build.py

Папкой, а не одним файлом. Onefile при каждом запуске распаковывает себя
во временную папку: старт две-три секунды и лишний износ диска, а «Вахту»
запускают каждый день и держат запущенной. Инсталлер всё равно кладёт
папку целиком, так что единственное, ради чего onefile был удобен —
«скачал и запустил», — закрывается инсталлером.

Статика веб-интерфейса и иконка едут внутрь бандла, `paths.resources()`
достаёт их оттуда.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
NAME = "Вахта"
DIST = ROOT / "dist" / NAME


def folder_size(path: Path) -> float:
    return sum(f.stat().st_size for f in path.rglob("*") if f.is_file()) / 1024 / 1024


def main() -> int:
    try:
        import PyInstaller  # noqa: F401
    except ImportError:
        print("PyInstaller is missing. Install it with the following command.")
        print(r"    env\Scripts\python.exe -m pip install pyinstaller")
        return 1

    # --clean и --noconfirm пересобирают только эту программу. В dist могут
    # лежать предыдущие установщики, а в build — инструменты проверки переводов.
    if (DIST / "data").exists():
        print(f"{DIST} contains application data. Build in a separate copy of the project.")
        return 1
    subprocess.run([sys.executable, str(ROOT / "installer" / "messages.py")],
                   cwd=ROOT, check=True)

    # иконку пересобираем сами: она рисуется тем же кодом, что и знак в трее,
    # и разойтись с ним не должна
    sys.path.insert(0, str(ROOT))
    from vahta import __version__, mark
    from vahta.paths import ICO_PATH

    mark.save_ico(ICO_PATH)

    # версию инсталлер берёт отсюда, а не пишет у себя: второй список версий
    # однажды разошёлся бы с первым
    (ROOT / "installer" / "version.iss").write_text(
        f'#define AppVersion "{__version__}"\n', "utf8"
    )

    args = [
        sys.executable, "-m", "PyInstaller",
        "--noconfirm", "--clean",
        "--onedir",
        "--noconsole",
        "--name", NAME,
        "--icon", str(ICO_PATH),
        "--add-data", f"{ROOT / 'vahta' / 'static'}{os.pathsep}vahta/static",
        # база игр для подсказок при вводе. Собирается отдельно
        # (`tools/games.py`) и сама не обновляется: сборка не должна требовать
        # ни сети, ни ключей Twitch — поэтому дата базы просто печатается ниже,
        # чтобы забытое обновление было видно глазами
        "--add-data", f"{ROOT / 'vahta' / 'games.json.gz'}{os.pathsep}vahta",
        # uvicorn и fastapi подтягивают часть модулей динамически
        "--hidden-import", "uvicorn.loops.asyncio",
        "--hidden-import", "uvicorn.protocols.http.h11_impl",
        "--hidden-import", "uvicorn.protocols.websockets.wsproto_impl",
        "--hidden-import", "uvicorn.lifespan.on",
        # окно: pywebview выбирает бэкенд в рантайме и везёт с собой JS,
        # а winforms-бэкенд держится на pythonnet и его сборках .NET
        "--collect-all", "webview",
        "--collect-all", "clr_loader",
        "--collect-all", "pythonnet",
        "--collect-submodules", "vahta",
        str(ROOT / "main.py"),
    ]
    from vahta import games
    база = ROOT / "vahta" / games.ИМЯ
    if not база.is_file():
        print(rf"{база.name} is missing. Run env\Scripts\python.exe tools\games.py to build it.")
        return 1
    print(f"Game catalog built on {games.собрана(база) or '?'} "
          f"({база.stat().st_size / 1000:.0f} KB)")

    print("Building Vahta...")
    result = subprocess.run(args, cwd=ROOT)
    if result.returncode:
        return result.returncode

    exe = DIST / f"{NAME}.exe"
    if not exe.exists():
        print(f"PyInstaller finished without creating {exe}.")
        return 1

    print(f"\nBuilt {exe} ({folder_size(DIST):.0f} MB total).")
    print("Vahta stores application data in the data folder next to the executable.")
    print("Compile installer/vahta.iss with Inno Setup 6.5 or later to build the installer.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
