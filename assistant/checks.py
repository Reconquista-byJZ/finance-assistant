"""Проверки между моделью и человеком. Каждая либо пропускает, либо бросает Stop, и тогда вместо цифры выходит причина."""
from __future__ import annotations

import re
from collections import Counter

import sqlglot
from sqlglot import exp

from .metrics import VIEWS

PROVED, ASK, NO_DATA = "Проверено", "Нужно уточнение", "Недостаточно данных"
MAX_ROWS = 200
NUMBERS = ("amount_kzt", "cnt")     # столбцы с цифрами; всё остальное в строке результата это её подпись


class Stop(Exception):
    """Проверка не прошла: ответа не будет, человек увидит причину и статус."""

    def __init__(self, reason: str, status: str = NO_DATA):
        super().__init__(reason)
        self.reason, self.status = reason, status


# Из чего может состоять SQL модели. WITH, JOIN, UNION, подзапросов, CAST и VALUES в списке нет, поэтому они запрещены.
ALLOWED_SQL = {getattr(exp, name) for name in (
    "Select Distinct From Table Identifier Column Alias Star Sum Count Where And Or Not Paren EQ NEQ GT GTE LT LTE Between In Is Null Literal "
    "Placeholder Group Order Ordered Limit").split()}


def check_sql(sql: str | None, view: str, numbers: set[int], values: dict[str, str]) -> str:
    """Проверяет SQL модели до запуска. Выполняется не её текст, а запрос, заново собранный из проверенного разбора.

    numbers — суммы из вопроса и найденных пунктов, values — названия для меток вида :department, их ставит код.
    """
    try:
        trees = sqlglot.parse(sql or "", read="sqlite")
    except sqlglot.errors.SqlglotError:
        raise Stop("SQL модели не разобрать. Запрос не выполнялся.") from None
    if len(trees) != 1 or type(trees[0]) is not exp.Select:
        raise Stop("Разрешён ровно один SELECT, модель прислала другое. Запрос не выполнялся.")
    tree = trees[0]
    if extra := sorted({type(node).__name__ for node in tree.walk() if type(node) not in ALLOWED_SQL}):
        raise Stop(f"В SQL модели запрещённая конструкция ({', '.join(extra)}). Запрос не выполнялся.")
    if [table.sql() for table in tree.find_all(exp.Table)] != [view]:
        raise Stop(f"SQL модели обращается не к витрине {view}. Запрос не выполнялся.")
    # Неизвестное имя в двойных кавычках SQLite молча превращает в текст: "5000000" стало бы суммой мимо базы.
    if {column.name for column in tree.find_all(exp.Column)} - {*VIEWS[view].columns, "cnt"}:
        raise Stop("В SQL модели столбец, которого нет в витрине. Запрос не выполнялся.")

    selected = []
    for item in (item.unalias() for item in tree.expressions):      # имена столбцов результата задаёт код, а не модель
        if type(item) is exp.Sum and item.this.sql() == "amount_kzt":
            item = exp.alias_(item, "amount_kzt")
        elif type(item) is exp.Count and type(item.this) is exp.Star:
            item = exp.alias_(item, "cnt")
        elif type(item) not in (exp.Column, exp.Star):
            raise Stop("В SQL модели вместо столбца стоит своё значение. Запрос не выполнялся.")
        selected.append(item)
    tree.set("expressions", selected)

    for literal in tree.args["where"].find_all(exp.Literal) if tree.args.get("where") else ():
        if not literal.is_string and not (literal.this.isdigit() and int(literal.this) in numbers):
            raise Stop("В условии SQL модели сумма, которой нет ни в вопросе, ни в действующем пункте документа. Запрос не выполнялся.")
    for mark in list(tree.find_all(exp.Placeholder)):
        if mark.name not in values:
            raise Stop("В SQL модели отбор, которого нет в вопросе. Запрос не выполнялся.")
        mark.replace(exp.Literal.string(values[mark.name]))
    return tree.limit(MAX_ROWS).sql(dialect="sqlite", comments=False)


def reconcile(rows: list[dict], facts: list[dict]) -> None:
    """Результат SQL против второго счёта, строка к строке. Подходят только сами записи или полный итог по каждой подписи.

    Сложить строки и сравнить общий итог мало: человек видит строки, и часть суммы под целым названием его обманет.
    """
    if not facts and all(value in (None, 0) for row in rows for value in row.values()):
        return
    if any(fact["amount_kzt"] is None for fact in facts):       # SUM такую запись молча пропустит
        raise Stop("В базе есть запись без суммы, итог вышел бы неполным. Ответ не выдан.")
    columns = list(rows[0]) if rows else []
    totals = {}
    for fact in facts:
        total = totals.setdefault(tuple(fact[c] for c in columns if c not in NUMBERS), {**fact, "amount_kzt": 0, "cnt": 0})
        total["amount_kzt"] += fact["amount_kzt"]
        total["cnt"] += 1

    def lines(table) -> Counter:
        return Counter(tuple(row[c] for c in columns) for row in table)

    if lines(rows) != lines(totals.values()) and ("cnt" in columns or lines(rows) != lines(facts)):
        raise Stop("Сверка не сошлась: запрос модели и второй счёт по исходным записям дали разное. Цифру не показываю. "
                   "Спросите точнее: один показатель, один период, название отдела или клиента.")


def check_numbers(text: str, numbers: set[int], labels: set[str]) -> None:
    """Последняя сверка, в обе стороны: числа ответа есть в результате запроса, и все числа результата есть в ответе.

    labels — даты, названия и комментарии из того же результата, цифры внутри них не считаются.
    """
    for label in sorted(labels, key=len, reverse=True):
        text = text.replace(label, " ")
    shown, real = {int(n.replace(" ", "")) for n in re.findall(r"\d{1,3}(?: \d{3})+(?!\d)|\d+", text)}, {abs(n) for n in numbers}
    if shown - real:
        raise Stop("В тексте ответа число, которого нет в результате запроса. Ответ не выдан.")
    if real - shown:
        raise Stop("В текст ответа попала только часть результата запроса. Ответ не выдан.")
