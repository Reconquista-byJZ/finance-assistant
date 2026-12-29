"""Добавка: запись ответов модели. Проверяющий повторяет прогон без ключа. Удалите файл, и вход исчезнет, остальное работает.

Ключ записи — отпечаток всего, что ушло модели. Изменился вопрос, документ, промпт или дата: запись не подойдёт,
и программа скажет, что нужен ключ, а не выдаст чужой ответ. Проверки идут заново при каждом повторе, записан только ответ модели.
"""
from __future__ import annotations

import hashlib
import json
from datetime import date
from pathlib import Path

from assistant.llm import MODEL, SYSTEM, ModelError

FILE = Path(__file__).resolve().parent.parent / "data" / "tape.json"


def _read() -> dict:
    return json.loads(FILE.read_text(encoding="utf-8")) if FILE.exists() else {"today": None, "model": MODEL, "via": "", "replies": {}}


def _key(user: str) -> str:
    return hashlib.sha256(f"{SYSTEM}\n{user}".encode()).hexdigest()[:20]


def ask(user: str) -> dict:
    found = _read()["replies"].get(_key(user))
    if found is None:
        raise ModelError("в записи ответов этого вопроса нет, нужен ключ. Впишите ANTHROPIC_API_KEY в файл .env и повторите с --via api")
    return found["reply"]


def today() -> date | None:
    """Дата записи: «сейчас» при повторе значит тот же день, что и при записи."""
    day = _read()["today"]
    return date.fromisoformat(day) if day else None


def label() -> str:
    tape = _read()
    return f"повтор по записи ответов модели {tape['model']} от {tape['today']}, записана через {tape['via']}"


def save(replies: dict[str, dict], day: date, via: str) -> None:
    lines = {_key(user): {"question": user.split("<question>\n")[1].split("\n</question>")[0], "reply": reply} for user, reply in replies.items()}
    text = json.dumps({"today": day.isoformat(), "model": MODEL, "via": via, "replies": lines}, ensure_ascii=False, indent=1)
    FILE.write_text(text + "\n", encoding="utf-8", newline="\n")
