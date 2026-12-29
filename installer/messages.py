"""Собрать языки Inno Setup из словарей приложения перед вызовом ISCC."""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from vahta.i18n import LANGS  # noqa: E402

# Inno выбирает первый язык, если язык Windows не поддерживается.
# Для es-MX берём стандартный испанский мастер, с отдельным LANGID и текстами Vahta.
LANGUAGE_FILES = {
    "en": "compiler:Default.isl",
    "fr": r"compiler:Languages\French.isl",
    "ru": r"compiler:Languages\Russian.isl",
    "de": r"compiler:Languages\German.isl",
    "es": r"compiler:Languages\Spanish.isl",
    "es-MX": r"compiler:Languages\Spanish.isl",
    "it": r"compiler:Languages\Italian.isl",
    "pt": r"compiler:Languages\Portuguese.isl",
    "pl": r"compiler:Languages\Polish.isl",
    "cs": r"compiler:Languages\Czech.isl",
    "sk": r"compiler:Languages\Slovak.isl",
    "hu": r"compiler:Languages\Hungarian.isl",
    "ro": r"languages\Romanian.isl",
    "tr": r"compiler:Languages\Turkish.isl",
    "ja": r"compiler:Languages\Japanese.isl",
    "ko": r"compiler:Languages\Korean.isl",
    "zh-CN": r"languages\ChineseSimplified.isl",
}
MESSAGES = (
    "desktop", "shortcuts", "autostart", "startup", "launch",
    "update", "keep", "webview", "delete", "reminder",
)


def message(lang: str, key: str, value: str) -> str:
    """Не допускать подстановок препроцессора и новых строк сценария из JSON."""
    if (not isinstance(value, str) or not value.strip() or value.rstrip().endswith("\\")
            or re.search(r"[%\x00-\x1f\x7f\u2028\u2029]", value)):
        raise ValueError(f"{lang}: {key}")
    if key == "update":
        if value.count("{previous}") != 1 or value.count("{version}") != 1:
            raise ValueError(f"{lang}: installer.update")
        value = value.replace("{previous}", "%1").replace("{version}", "%2")
    if "{" in value or "}" in value:
        raise ValueError(f"{lang}: {key}")
    return value


def generate(locales: Path, build: Path) -> None:
    if set(LANGUAGE_FILES) != set(LANGS):
        raise ValueError(f"Installer and application languages differ for {set(LANGS) ^ set(LANGUAGE_FILES)}")
    markers = build / "installer-locales"
    markers.mkdir(parents=True, exist_ok=True)
    lines = ["[Languages]"]
    options = ["[LangOptions]", "es_MX.LanguageID=$080A"]
    messages = ["[CustomMessages]"]
    files = ["[Files]"]
    for lang, source in LANGUAGE_FILES.items():
        # Дефис допустим в BCP 47, но не в имени языка Inno.
        name = lang.replace("-", "_")
        lines.append(f'Name: "{name}"; MessagesFile: "{source}"')
        options.append(f'{name}.LanguageName={message(lang, "language", LANGS[lang])}')
        catalog = json.loads((locales / f"{lang}.json").read_text("utf8"))
        brand = "Вахта" if lang == "ru" else "Vahta"
        messages.append(f"{name}.VahtaName={brand}")
        for key in MESSAGES:
            value = message(lang, key, catalog[f"installer.{key}"])
            messages.append(f"{name}.Vahta{key.capitalize()}={value}")

        # Обычный файл Inno. Удаляется вместе с программой, данные не затрагивает.
        (markers / f"{lang}.txt").write_text(lang, "ascii")
        files.append(
            rf'Source: "..\build\installer-locales\{lang}.txt"; DestDir: "{{app}}"; '
            f'DestName: "setup-lang.txt"; Languages: {name}; Flags: ignoreversion'
        )
    (build / "installer-messages.iss").write_text(
        "\n".join(lines + options + messages + files) + "\n", "utf8"
    )


if __name__ == "__main__":
    generate(ROOT / "vahta" / "static" / "locales", ROOT / "build")
