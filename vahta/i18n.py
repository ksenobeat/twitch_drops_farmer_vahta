"""Один язык на экземпляр Вахты: интерфейс, служба, трей и бот одного владельца."""

from __future__ import annotations

import html
import json
import locale
import os
import re
import sys
from functools import cache
from pathlib import Path

from .paths import STATIC_DIR

# Код BCP 47 в настройках и имени файла. Названия человек должен узнавать
# и в незнакомом интерфейсе. Порядок одинаков в мастере, панели и установщике.
LANGS = {
    "en": "English",
    "fr": "Français",
    "ru": "Русский",
    "de": "Deutsch",
    "es": "Español (España)",
    "es-MX": "Español (México)",
    "it": "Italiano",
    "pt": "Português (Portugal)",
    "pl": "Polski",
    "cs": "Čeština",
    "sk": "Slovenčina",
    "hu": "Magyar",
    "ro": "Română",
    "tr": "Türkçe",
    "ja": "日本語",
    "ko": "한국어",
    "zh-CN": "简体中文",
}
LOCALES = STATIC_DIR / "locales"
_lang = "ru"


def lang() -> str:
    return _lang


def set_lang(value: str) -> None:
    global _lang
    _lang = value if value in LANGS else "ru"


def normalize(value: str) -> str | None:
    """Языки среды могут содержать регион, письменность и кодировку."""
    tag = value.strip().split(".")[0].split("@")[0].replace("_", "-").lower()
    parts = tag.split("-")
    if parts[0] == "zh":
        return "zh-CN"
    if parts[0] == "es" and "mx" in parts:
        return "es-MX"
    return parts[0] if parts[0] in LANGS else None


def detect() -> str:
    """Только для первого запуска. Сохранённый выбор разбирает Settings."""
    if forced := normalize(os.environ.get("VAHTA_LANG", "")):
        return forced
    if getattr(sys, "frozen", False):
        try:
            marker = Path(sys.executable).with_name("setup-lang.txt")
            if choice := normalize(marker.read_text("ascii")):
                return choice
        except (OSError, UnicodeError):
            pass
    if sys.platform == "win32":
        try:
            import ctypes

            # Полный LANGID важен для Мексики. Нужен язык интерфейса Windows,
            # региональные настройки дат могут отличаться от него.
            langid = ctypes.windll.kernel32.GetUserDefaultUILanguage()
            name = ctypes.create_unicode_buffer(85)
            if ctypes.windll.kernel32.LCIDToLocaleName(langid, name, len(name), 0):
                return normalize(name.value) or "en"
        except (AttributeError, OSError):
            pass
    for key in ("LC_ALL", "LC_MESSAGES", "LANGUAGE", "LANG"):
        for value in os.environ.get(key, "").split(":"):
            if code := normalize(value):
                return code
    try:
        return normalize(locale.getlocale()[0] or "") or "en"
    except ValueError:
        return "en"


@cache
def catalog(code: str) -> dict:
    """Подгружаем только выбранный язык и английскую страховку для новых строк."""
    if code not in LANGS:
        raise ValueError(code)
    try:
        words = json.loads((LOCALES / f"{code}.json").read_text("utf8"))
    except (OSError, ValueError):
        if code == "en":
            raise
        words = {}
    return words if code == "en" else {**catalog("en"), **words}


def L(key: str, **params) -> str:
    return catalog(_lang)[key].format_map(params)


def plural_category(code: str, count: int) -> str:
    """Кардинальные формы целых счётчиков, как Intl.PluralRules в окне."""
    n = abs(count)
    if code in ("zh-CN", "ja", "ko"):
        return "other"
    if code in ("ru", "pl"):
        if n == 1 or (code == "ru" and n % 10 == 1 and n % 100 != 11):
            return "one"
        if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14:
            return "few"
        return "many"
    if n == 1 or (code == "fr" and n == 0):
        return "one"
    if code in ("cs", "sk") and 2 <= n <= 4:
        return "few"
    if code == "ro" and (n == 0 or 1 <= n % 100 <= 19):
        return "few"
    return "other"


def P(n: int, key: str) -> str:
    code = _lang
    forms = catalog(code)[key]
    return forms.get(plural_category(code, n), forms["other"])


def render_page(page: str) -> str:
    """Весь текст приходит с первым ответом, без отдельного запроса и мерцания."""
    code = lang()
    words = {k: v for k, v in catalog(code).items() if k.startswith(("ui.", "plural."))}
    page = page.replace('<html lang="ru">', f'<html lang="{code}">', 1)
    page = re.sub(r"{{(ui\.\w+)}}", lambda m: html.escape(words[m[1]]), page)
    # Содержимое script[type=application/json] тоже может закрыть </script>.
    data = json.dumps({"words": words, "languages": LANGS}, ensure_ascii=False)
    return page.replace("{{catalog}}", data.replace("<", r"\u003c"), 1)
