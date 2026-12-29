"""Localized application state and English diagnostics."""

from __future__ import annotations

from datetime import datetime

from .i18n import L, catalog, lang


class Message(str):
    """Keep translation keys and arguments for exceptions and notifications.

    The UI can translate a stored status again after a language change.
    Diagnostics use the same key and arguments with the English catalog.
    """

    key: str
    params: dict

    def __new__(cls, key: str, **params):
        value = super().__new__(cls, L(key, **params))
        value.key = key
        value.params = params
        return value

    @property
    def identity(self) -> tuple[str, dict]:
        return self.key, self.params


def localized(text: str) -> str:
    if isinstance(text, Message):
        return L(text.key, **text.params)
    return text


def english(value: object) -> str:
    """Render a diagnostic without changing the process-wide UI language.

    Exception.args preserves the Message even when str(exc) would lose its
    key. Keep opaque data such as game titles and file names verbatim.
    """
    if isinstance(value, BaseException) and len(value.args) == 1 and isinstance(value.args[0], Message):
        value = value.args[0]
    if isinstance(value, Message):
        params = {key: english(arg) if isinstance(arg, (Message, BaseException)) else arg
                  for key, arg in value.params.items()}
        return catalog("en")[value.key].format_map(params)
    return str(value)


def short_datetime(moment: datetime | None) -> str:
    """A short local date and time for notifications and bot messages."""
    if moment is None:
        return "?"
    pattern = {
        "en": "%m/%d", "fr": "%d/%m", "es": "%d/%m", "es-MX": "%d/%m",
        "it": "%d/%m", "pt": "%d/%m", "hu": "%m. %d.", "ja": "%m/%d",
        "ko": "%m. %d.", "zh-CN": "%m/%d",
    }.get(lang(), "%d.%m")
    return moment.astimezone().strftime(pattern + " %H:%M")
