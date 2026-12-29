"""Проверки между моделью и человеком. Каждая либо пропускает, либо бросает Stop, и тогда вместо цифры выходит причина."""
from __future__ import annotations

import re

import sqlglot
from sqlglot import exp

from .metrics import VIEWS

PROVED, ASK, NO_DATA = "Проверено", "Нужно уточнение", "Недостаточно данных"
MAX_ROWS = 200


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
    """Результат SQL против второго счёта: те же группы, те же суммы, ничего не потеряно и не добавлено."""
    if not facts and all(value in (None, 0) for row in rows for value in row.values()):
        return
    columns = list(rows[0]) if rows else []
    keys = [c for c in columns if c not in ("amount_kzt", "cnt")]

    def groups(records: list[dict]) -> dict[tuple, dict]:
        result = {}
        for record in records:
            group = result.setdefault(tuple(record[k] for k in keys), {"amount_kzt": 0, "cnt": 0})
            group["amount_kzt"] += record.get("amount_kzt") or 0
            group["cnt"] += record.get("cnt", 1)
        return result

    ours, theirs = groups(facts), groups(rows)
    same = ours.keys() == theirs.keys() and all(ours[k][c] == theirs[k][c] for k in ours for c in ("amount_kzt", "cnt") if c in columns)
    if not rows or not same:
        raise Stop("Сверка не сошлась: запрос модели и второй счёт по исходным записям дали разное. Цифру не показываю. "
                   "Спросите точнее: один показатель, один период, название отдела или клиента.")


def check_numbers(text: str, numbers: set[int], labels: set[str]) -> None:
    """Последняя сверка: каждое число готового ответа есть в результате запроса. labels — даты, названия и комментарии из него же."""
    for label in sorted(labels, key=len, reverse=True):
        text = text.replace(label, " ")
    for number in re.findall(r"\d{1,3}(?: \d{3})+(?!\d)|\d+", text):
        if int(number.replace(" ", "")) not in {abs(n) for n in numbers}:
            raise Stop("В тексте ответа число, которого нет в результате запроса. Ответ не выдан.")
