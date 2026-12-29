"""Переводимые статусы, которые переживают смену языка в работающей службе."""

from __future__ import annotations

from datetime import datetime

from .i18n import L, lang


class Message(str):
    """Текст для исключений и уведомлений с исходным ключом и параметрами.

    В журнале остаётся строка на момент события. Для очередной выдачи в окно
    или бот переводим заново. Повтор ошибки определяем независимо от языка.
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


def short_datetime(moment: datetime | None) -> str:
    """Локальное время со сроком без года для уведомлений и сообщений бота."""
    if moment is None:
        return "?"
    pattern = {
        "en": "%m/%d", "fr": "%d/%m", "es": "%d/%m", "es-MX": "%d/%m",
        "it": "%d/%m", "pt": "%d/%m", "hu": "%m. %d.", "ja": "%m/%d",
        "ko": "%m. %d.", "zh-CN": "%m/%d",
    }.get(lang(), "%d.%m")
    return moment.astimezone().strftime(pattern + " %H:%M")
