"""Слова ответа. Весь текст собирает код из готовых фраз, числа и названия берёт из проверенного результата.

Фраза модели до человека не доходит. Она нужна для проверки: вписала число или назвала другой показатель, значит, верить ей нельзя.
"""
from __future__ import annotations

import re

from .checks import Stop
from .metrics import METRICS, UNDEFINED, Metric
from .question import MONTHS, Question, simplify, without

SAY = {"paid": "оплачен", "partial": "оплачен частично", "unpaid": "не оплачен", "cancelled": "отменён", "payment": "платёж", "refund": "возврат"}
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
    return {show_cell(c, v) for row in rows for c, v in row.items() if c not in ("amount_kzt", "cnt")}


def show_row(row: dict) -> str:
    about = ", ".join(show_cell(c, v) for c, v in row.items() if c not in ("amount_kzt", "cnt"))
    values = [money(row["amount_kzt"])] if "amount_kzt" in row else []
    values += [f"записей {row['cnt']}"] if "cnt" in row else []
    return "• " + ": ".join(filter(None, (about, ", ".join(values))))


def headline(metric: Metric, q: Question) -> str:
    """Что посчитано, за когда и по какому отбору: «Расходы за май 2025 года, отдел «Маркетинг»»."""
    chosen = [FILTER[column].format(SAY.get(name, name)) for column, names in q.filters.items() for name in names]
    chosen += [f"сумма {sign} {money(amount)}" for sign, amount in q.conditions]
    return ", ".join([f"{metric.title} {'на' if metric.needs == 'дата' else 'за'} {q.period.label}", *chosen])


def compose(head: str, rows: list[dict]) -> tuple[str, set[int]]:
    """Готовый текст и числа, которые имеют право в нём стоять."""
    total = sum(row.get("amount_kzt") or 0 for row in rows)
    numbers = {v for row in rows for v in row.values() if isinstance(v, int)} | {total}
    if set(rows[0]) - {"amount_kzt", "cnt"}:
        lines = [f"{head}:", *map(show_row, rows)] + ([f"Всего: {money(total)}"] if len(rows) > 1 and "amount_kzt" in rows[0] else [])
        return "\n".join(lines), numbers
    return f"{head}: {show_row(rows[0]).removeprefix('• ')}.", numbers


def check_phrase(phrase: str, metric: Metric, names: list[str]) -> None:
    """Модель пересказывает ответ своими словами с метками вместо чисел. Соврала в пересказе: ответа не будет. names — названия из отбора."""
    bare = simplify(without(re.sub(r"\{\w*\}", " ", phrase), names))
    if NUMERAL.search(bare):
        raise Stop("Модель вписала число сама, мимо метки. Такое число ничем не подтверждено, ответ не выдан.")
    named = next((m for m in METRICS.values() if re.search(m.words, bare)), None)
    if UNDEFINED.search(bare) or named and named.view != metric.view and not re.search(metric.words, bare):
        raise Stop(f"Модель назвала другой показатель, а посчитано вот что: {metric.title.lower()}. Ответ не выдан.")
