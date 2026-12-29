"""Документы (RAG). Один пункт документа — один фрагмент со сроком действия.

Поиск идёт в два шага: сначала код оставляет пункты, которые действовали на нужную дату, потом ранжирует их по общим словам с вопросом.
Подходящие пункты не обрезаются: сколько их нужно для полного ответа о правиле, решает код (needed), а не модель.
Новая версия документа добавляется файлом в папку docs: сроки и пороги код читает из текста.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, replace
from datetime import date, timedelta
from pathlib import Path

from .question import read_period, read_sums, simplify

FOLDER = Path(__file__).resolve().parent.parent / "docs"
FOREVER = "9999-12-31"
# Слова сравниваются по первым пяти буквам. Где корень один, а начало разное, или слово из вопроса в документах не встречается, помогает этот список.
SAME = {"трат": "расхо", "потрат": "расхо", "затрат": "расхо", "утвер": "согла", "одобр": "согла", "поступ": "плате", "финанс": "финди",
        "порог": "лимит", "долж": "задол", "долг": "задол", "заработ": "выруч"}
# Первые пять букв слов, по которым тему не узнать: они есть почти в любом вопросе о правилах.
NOISE = set("счита сумма перио дата даты отчет получ показ включ котор раньш отдел тенге".split())


class NoRule(Exception):
    """В документах нет пункта, который однозначно отвечает на вопрос."""


@dataclass(frozen=True)
class Clause:
    id: str             # «limits_v2#1»
    document: str       # «Лимиты согласования, версия 2»
    number: int
    text: str
    valid_from: str
    valid_to: str

    @property
    def name(self) -> str:
        return f"{self.document}, пункт {self.number}"

    def covers(self, start: str, end: str) -> bool:
        return self.valid_from <= end and self.valid_to >= start


def _read_file(path: Path) -> list[Clause]:
    paragraphs = [" ".join(p.split()) for p in path.read_text(encoding="utf-8").split("\n\n") if p.strip()]
    title, start, end = paragraphs[0], "0001-01-01", FOREVER
    for line in paragraphs[1:]:
        if line.startswith("Действует"):
            period, problem = read_period(line, date.min)
            if period is None:
                raise ValueError(f"{path.name}: срок действия не разобран, {problem}")
            start, end = period.start, FOREVER if "не установлен" in line else period.end
    clauses = [re.match(r"Пункт (\d+)\. (.+)", p) for p in paragraphs]
    return [Clause(f"{path.stem}#{m[1]}", title, int(m[1]), m[2], start, end) for m in clauses if m]


def load() -> list[Clause]:
    clauses = [c for path in sorted(FOLDER.glob("*.md")) for c in _read_file(path)]
    result = []
    for clause in clauses:      # новая версия закрывает предыдущую, даже если у той срок окончания не установлен
        family = clause.document.split(", версия")[0]
        later = [c.valid_from for c in clauses if c.document.split(", версия")[0] == family and c.valid_from > clause.valid_from]
        if later and min(later) <= clause.valid_to:
            clause = replace(clause, valid_to=(date.fromisoformat(min(later)) - timedelta(days=1)).isoformat())
        result.append(clause)
    return result


# ---------- поиск ----------

def _stems(text: str) -> set[str]:
    return {next((same for start, same in SAME.items() if word.startswith(start)), word[:5])
            for word in re.findall(r"[а-я]{4,}", simplify(text))}


def find(text: str, start: str, end: str) -> list[Clause]:
    """Все пункты, действовавшие в период и похожие на вопрос, от самого похожего."""
    valid = {c: _stems(f"{c.document} {c.text}") for c in load() if c.covers(start, end)}

    def score(words: set[str]) -> float:    # редкое слово весит больше, длинный пункт не выигрывает за счёт длины
        return sum(math.log(1 + len(valid) / sum(s in other for other in valid.values())) for s in _stems(text) & words) / math.sqrt(len(words))

    ranked = sorted(valid, key=lambda c: (-score(valid[c]), c.id))
    return _whole_scale([c for c in ranked if score(valid[c]) > 0], ranked)


def _whole_scale(chosen: list[Clause], among: list[Clause]) -> list[Clause]:
    """Лимиты это шкала: назван один порог, показываются все, иначе ответ неполный."""
    return [c for c in among if c in chosen or _limit(c) and any(map(_limit, chosen))]


def needed(text: str, clauses: list[Clause]) -> list[Clause]:
    """Пункты, без которых ответ о правиле неполный.

    Сначала те, где больше всего слов вопроса, потом те, что закрывают оставшиеся слова. Подошли одинаково: берутся все.
    """
    words, left, found = {c: _stems(f"{c.document} {c.text}") for c in clauses}, _stems(text) - NOISE, []
    while best := max((len(left & words[c]) for c in clauses), default=0):
        group = [c for c in clauses if len(left & words[c]) == best]
        found += group
        left -= set().union(*(words[c] for c in group))
    return _whole_scale(found, sorted(clauses, key=lambda c: c.id))


def by_term(term: str, start: str, end: str) -> Clause:
    """Пункт глоссария, который определяет показатель на эти даты."""
    fits = [c for c in load() if c.text.startswith(term) and c.covers(start, end)]
    if len(fits) != 1:
        raise NoRule(f"В документах нет единственного определения «{term}» на эти даты.")
    return fits[0]


# ---------- лимиты ----------

def _limit(clause: Clause) -> tuple[int, float, str] | None:
    """Порог из текста пункта: больше чего, до чего включительно и кто согласует."""
    who = re.search(r"соглас\w+ (.+?)\.?$", clause.text)
    if not who or not clause.text.startswith("Расход"):
        return None
    over, upto = re.search(r"свыше ([\d ]+)", clause.text), re.search(r"до ([\d ]+)", clause.text)
    if upto and "включительно" not in clause.text:
        raise ValueError(f"{clause.name}: не сказано, входит ли сам порог")
    return (int(over[1].replace(" ", "")) if over else 0, int(upto[1].replace(" ", "")) if upto else math.inf, who[1])


def limit_for(amount: int, day: str) -> tuple[Clause, str]:
    """Пункт лимитов и согласующий для суммы на дату."""
    fits = [(c, limit[2]) for c in load() if c.covers(day, day) and (limit := _limit(c)) and limit[0] < amount <= limit[1]]
    if len(fits) != 1:
        raise NoRule(f"На {day[8:]}.{day[5:7]}.{day[:4]} в документах нет действующего лимита согласования для такой суммы.")
    return fits[0]


def limits_of(approver: str, start: str, end: str) -> list[Clause]:
    """Пункты лимитов этого согласующего, действовавшие в период: при смене версии их два."""
    fits = [c for c in load() if c.covers(start, end) and (limit := _limit(c)) and limit[2] == approver]
    if not fits:
        raise NoRule("Лимиты согласования в этот период не действовали.")
    return fits


def numbers_in(clauses: list[Clause]) -> set[int]:
    return {amount for c in clauses for _, amount in read_sums(c.text)[0]}
