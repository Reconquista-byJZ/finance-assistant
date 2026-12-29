"""Слова ответа. Весь текст собирает код из готовых фраз, числа и названия берёт из проверенного результата.

Фраза модели до человека не доходит. Она нужна для проверки: вписала число или назвала другой показатель, значит, верить ей нельзя.
"""
from __future__ import annotations

import re

from .checks import NUMBERS, Stop
from .docs import FOREVER, Clause
from .metrics import METRICS, UNDEFINED, Metric
from .question import MONTHS, Question, simplify, without

SAY = {"paid": "оплачен", "partial": "оплачен частично", "unpaid": "не оплачен", "cancelled": "отменён", "payment": "платёж", "refund": "возврат"}
RECORD = {"date", "due_at", "invoice_id", "comment"}        # по этим столбцам видно, что строка это одна запись, а не итог по названию
FILTER = {"department": "отдел «{}»", "client": "клиент «{}»", "category": "категория «{}»", "status": "статус «{}»", "approver": "должен согласовать {}"}

# Число словами или цифрами.
NUMERAL = re.compile(r"\d|%|\b(?:миллион|миллиард|тысяч|тыс|млн|млрд|процент|нол[яьюе]|нул[ьяюеи]|один|одна|одно|одну|одной|одного|дв[аеуо]|три|тр[её]х|тр[её]м|трет"
                     r"|четыр|четверт|пят|шест|сем[ьи]|восем|восьм|девят|десят|сорок|сто\b|сот[не]|полтор|полови|полмил|втрое|вчетверо|вполовину)\w*")


def money(amount: int) -> str:
    return f"{amount:,}".replace(",", " ").replace("-", "−") + " тенге"


def day(iso: str) -> str:
    return f"{iso[8:10]}.{iso[5:7]}.{iso[:4]}"


def show_cell(column: str, value) -> str:
    if value is None:
        return "без комментария" if column == "comment" else "не указано"
    value = "".join(ch if ch.isprintable() else " " for ch in str(value))   # управляющие символы из базы в консоль не попадут
    if column == "date":
        return day(value)
    if column == "due_at":
        return f"срок оплаты {day(value)}"
    if column == "month":
        return f"{MONTHS[int(value[5:7]) - 1]} {value[:4]} года"
    if column == "invoice_id":
        return f"счёт № {value}"
    return f"«{value}»" if column == "comment" else SAY.get(value, value)


def labels(rows: list[dict]) -> set[str]:
    return {show_cell(c, v) for row in rows for c, v in row.items() if c not in NUMBERS}


def about(row: dict) -> str:
    """Подпись строки: всё в ней, кроме суммы и количества."""
    return ", ".join(show_cell(c, v) for c, v in row.items() if c not in NUMBERS)


def value(row: dict) -> str:
    return ", ".join(money(row[c]) if c == "amount_kzt" else f"записей {row[c]}" for c in NUMBERS if c in row)


def show_row(row: dict) -> str:
    return "• " + ": ".join(filter(None, (about(row), value(row))))


def show_clause(clause: Clause) -> str:
    """Пункт дословно. Если у него есть срок, срок стоит впереди: в одном периоде могли действовать две версии."""
    if clause.valid_from == "0001-01-01":
        return f"«{clause.text}»"
    return f"С {day(clause.valid_from)}{'' if clause.valid_to == FOREVER else f' по {day(clause.valid_to)}'}: «{clause.text}»"


def headline(metric: Metric, q: Question) -> str:
    """Что посчитано, за когда и по какому отбору: «Расходы за май 2025 года, отдел «Маркетинг»»."""
    chosen = [FILTER[column].format(SAY.get(name, name)) for column, names in q.filters.items() for name in names]
    chosen += [f"сумма {sign} {money(amount)}" for sign, amount in q.conditions]
    return ", ".join([f"{metric.title} {'на' if metric.needs == 'дата' else 'за'} {q.period.label}", *chosen])


def compose(head: str, rows: list[dict]) -> tuple[str, set[int]]:
    """Готовый текст и числа, которые обязаны в нём стоять. В текст идёт каждая строка результата, одной цифрой отвечает только одна строка."""
    if len({*map(about, rows)}) < len(rows) and not RECORD & {*rows[0]}:       # названий нет или они повторяются
        raise Stop("Запрос модели вернул несколько цифр, и по ним не видно, что к чему относится. Ответ не выдан. "
                   "Спросите, как их разложить, например «по клиентам» или «по отделам».")
    total = {c: sum(row[c] or 0 for row in rows) for c in NUMBERS if c in rows[0]}
    numbers = {row[c] for row in (*rows, total) for c in total}
    if set(rows[0]) - {*NUMBERS}:
        return "\n".join([f"{head}:", *map(show_row, rows)] + ([f"Всего: {value(total)}"] if len(rows) > 1 else [])), numbers
    return f"{head}: {value(rows[0])}.", numbers


def check_phrase(phrase: str, metric: Metric, names: list[str]) -> None:
    """Модель пересказывает ответ своими словами с метками вместо чисел. Соврала в пересказе: ответа не будет. names — названия из отбора."""
    bare = simplify(without(re.sub(r"\{\w*\}", " ", phrase), names))
    if NUMERAL.search(bare):
        raise Stop("Модель вписала число сама, мимо метки. Такое число ничем не подтверждено, ответ не выдан.")
    named = next((m for m in METRICS.values() if re.search(m.words, bare)), None)
    if UNDEFINED.search(bare) or named and named.view != metric.view and not re.search(metric.words, bare):
        raise Stop(f"Модель назвала другой показатель, а посчитано вот что: {metric.title.lower()}. Ответ не выдан.")
