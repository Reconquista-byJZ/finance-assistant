"""Показ ответа: в консоли и в results.md. Здесь же прогон списка вопросов."""
from __future__ import annotations

import hashlib
import html
import json
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from typing import Callable

from . import db, llm
from .pipeline import Answer, answer

NO_SQL = "не выполнялся"


def to_text(a: Answer, checks: bool = False) -> str:
    """Консоль: ответ, под ним статус, источник и SQL. Тексты пунктов целиком есть в results.md, проверки видны с параметром --checks."""
    lines = [a.text, *a.notes, "", f"Статус:   {a.status}"]
    if a.sources or a.sql:
        lines += ["Источник: " + "; ".join(s.split(":")[0] for s in a.sources), f"SQL:      {a.sql or NO_SQL}"]
    if checks:
        lines += ["Проверки:", *(f"  {'+' if ok else '-'} {step}" for ok, step in a.steps)]
    return "\n".join(lines)


def questions(part: str) -> list[dict]:
    return json.loads((db.DATA / "questions.json").read_text(encoding="utf-8"))[part]


def run(items: list[dict], ask_model: Callable[[str], dict], today: date) -> list[Answer]:
    """Вопросы независимы, поэтому идут по пять сразу. Порядок ответов сохраняется."""
    with ThreadPoolExecutor(5) as pool:
        return list(pool.map(lambda i: answer(i["text"], db.make_role(i["role"], i["dept"]), ask_model, today), items))


def checksum() -> str:
    return hashlib.sha256(db.DB_FILE.read_bytes()).hexdigest()


def _safe(text: str) -> str:
    """Текст из базы не должен стать разметкой."""
    return "".join(f"\\{ch}" if ch in "\\`*_[]|#" else ch for ch in html.escape(text, quote=False))


def _block(number: str, a: Answer) -> str:
    lines = [f"### {number}. {_safe(a.question)}", "", f"Роль: {_safe(a.role)}. Статус: **{a.status}**", "", *(_safe(line) + "  " for line in a.text.split("\n")), ""]
    lines += [*(f"Примечание: {_safe(note)}  " for note in a.notes), *([""] if a.notes else [])]
    lines += ["Источник: " + ("; ".join(map(_safe, a.sources)) or "нет"), ""]
    return "\n".join(lines + (["```sql", a.sql, "```", ""] if a.sql else [f"SQL: {NO_SQL}.", ""]))


def facts(via: str, today: date, before: str, after: str) -> dict[str, str]:
    """Обстоятельства прогона: без них результат нельзя ни повторить, ни проверить."""
    return {"Вход в модель": via, "Модель": llm.MODEL, "«Сейчас» в вопросах": today.isoformat(), "SHA-256 базы до прогона": before, "SHA-256 базы после": after,
            "База": "не изменилась" if before == after else "ИЗМЕНИЛАСЬ"}


def to_markdown(facts: dict[str, str], control: list[Answer], extra: list[Answer]) -> str:
    head = ["# Результат прогона", "", "Файл создан командой `python run.py check`.", "", *(f"- {name}: {value}" for name, value in facts.items()), "",
            "| № | Роль | Вопрос | Статус |", "|---|---|---|---|"]
    head += [f"| {i} | {_safe(a.role)} | {_safe(a.question)} | {a.status} |" for i, a in enumerate(control, 1)]
    body = ["", "## Десять вопросов задания", "", *(_block(str(i), a) for i, a in enumerate(control, 1)),
            "## Пять вопросов не из списка", "", *(_block(f"Д{i}", a) for i, a in enumerate(extra, 1))]
    return "\n".join(head + body)
