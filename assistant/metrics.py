"""Показатели. Каждый описан здесь дважды: витрина для SQL модели и второй счёт на Python.

Витрина уже содержит правило глоссария (например, возврат со знаком минус), поэтому модели остаётся только выбрать строки.
Второй счёт идёт по сырым строкам базы и ничего не знает ни о витрине, ни о SQL модели: сошлись две дороги — цифре можно верить.
"""
from __future__ import annotations

import operator
import re
from dataclasses import dataclass
from typing import Callable

from . import docs
from .question import Question, simplify

NO_CATEGORY = "Без категории"


class BrokenData(Exception):
    """В базе есть запись, с которой сумму нельзя посчитать честно."""


# ---------- дорога 1: витрины, их видит SQL модели ----------

@dataclass(frozen=True)
class View:
    about: str
    columns: tuple[str, ...]
    sql: str        # department_id нужен фильтру роли, в саму витрину он не попадает


_INVOICE = "JOIN clients c ON c.id = i.client_id JOIN departments d ON d.id = i.department_id"

VIEWS = {
    "v_revenue": View(
        "платежи с плюсом, возвраты с минусом", ("date", "month", "client", "department", "type", "amount_kzt"),
        f"""SELECT p.paid_at AS date, substr(p.paid_at, 1, 7) AS month, c.name AS client, d.name AS department, i.department_id, p.type,
                   CASE p.type WHEN 'refund' THEN -p.amount_kzt ELSE p.amount_kzt END AS amount_kzt
            FROM payments p JOIN invoices i ON i.id = p.invoice_id {_INVOICE}"""),
    "v_overdue": View(
        "просроченный остаток каждого счёта, уже посчитан на дату из вопроса", ("invoice_id", "due_at", "client", "department", "amount_kzt"),
        f"""SELECT * FROM (
              SELECT i.id AS invoice_id, i.due_at, c.name AS client, d.name AS department, i.department_id,
                     i.amount_kzt - COALESCE((SELECT SUM(p.amount_kzt) FROM payments p
                       WHERE p.invoice_id = i.id AND p.type = 'payment' AND p.paid_at <= :report_date), 0) AS amount_kzt
              FROM invoices i {_INVOICE}
              WHERE i.status <> 'cancelled' AND i.due_at < :report_date)
            WHERE amount_kzt > 0"""),
    "v_expenses": View(
        f"расходы, пустая категория показана как '{NO_CATEGORY}'", ("date", "month", "department", "category", "comment", "amount_kzt"),
        f"""SELECT e.spent_at AS date, substr(e.spent_at, 1, 7) AS month, d.name AS department, e.department_id,
                   COALESCE(NULLIF(e.category, ''), '{NO_CATEGORY}') AS category, e.comment, e.amount_kzt
            FROM expenses e JOIN departments d ON d.id = e.department_id"""),
    "v_invoices": View(
        "все выставленные счета, включая отменённые; status: paid, partial, unpaid, cancelled",
        ("invoice_id", "date", "month", "due_at", "client", "department", "status", "amount_kzt"),
        f"""SELECT i.id AS invoice_id, i.issued_at AS date, substr(i.issued_at, 1, 7) AS month, i.due_at, c.name AS client,
                   d.name AS department, i.department_id, i.status, i.amount_kzt
            FROM invoices i {_INVOICE}"""),
    "v_payments": View(
        "платежи (type = 'payment') и возвраты (type = 'refund'), все суммы с плюсом",
        ("date", "month", "invoice_id", "client", "department", "type", "amount_kzt"),
        f"""SELECT p.paid_at AS date, substr(p.paid_at, 1, 7) AS month, p.invoice_id, c.name AS client, d.name AS department,
                   i.department_id, p.type, p.amount_kzt
            FROM payments p JOIN invoices i ON i.id = p.invoice_id {_INVOICE}"""),
}


# ---------- дорога 2: второй счёт по сырым строкам ----------
# Каждая функция возвращает строки, из которых складывается показатель за период.

def _in_period(rows: list[dict], column: str, q: Question) -> list[dict]:
    return [{**r, "date": r[column], "month": r[column][:7]} for r in rows if q.period.start <= r[column] <= q.period.end]


SIGN = {"payment": 1, "refund": -1}


def _money_moves(raw: dict, q: Question) -> list[dict]:
    if raw["orphans"]:
        raise BrokenData("В базе есть платёж без счёта: сумма вышла бы неполной.")
    facts = _in_period(raw["payments"], "paid_at", q)
    if any(f["type"] not in SIGN for f in facts):
        raise BrokenData("В базе есть платёж неизвестного вида: не платёж и не возврат. Сумму честно не посчитать.")
    return facts


def count_revenue(raw: dict, q: Question) -> list[dict]:
    return [{**f, "amount_kzt": SIGN[f["type"]] * f["amount_kzt"]} for f in _money_moves(raw, q)]


def count_payments(raw: dict, q: Question) -> list[dict]:
    return [f for f in _money_moves(raw, q) if f["type"] == "payment"]


def count_refunds(raw: dict, q: Question) -> list[dict]:
    return [f for f in _money_moves(raw, q) if f["type"] == "refund"]


def count_overdue(raw: dict, q: Question) -> list[dict]:
    if raw["orphans"]:
        raise BrokenData("В базе есть платёж без счёта: долг вышел бы неверным.")
    day, facts = q.period.end, []
    for invoice in raw["invoices"]:
        paid = sum(p["amount_kzt"] for p in raw["payments"]
                   if p["invoice_id"] == invoice["invoice_id"] and p["type"] == "payment" and p["paid_at"] <= day)
        if invoice["status"] != "cancelled" and invoice["due_at"] < day and invoice["amount_kzt"] > paid:
            facts.append({**invoice, "amount_kzt": invoice["amount_kzt"] - paid})
    return facts


def count_expenses(raw: dict, q: Question) -> list[dict]:
    return [{**e, "category": e["category"] or NO_CATEGORY} for e in _in_period(raw["expenses"], "spent_at", q)]


def count_approvals(raw: dict, q: Question) -> list[dict]:
    # Порог берётся по дате каждого расхода: период может задеть обе версии лимитов.
    return [{**f, "approver": docs.limit_for(f["amount_kzt"], f["date"])[1]} for f in count_expenses(raw, q)]


def count_invoices(raw: dict, q: Question) -> list[dict]:
    return _in_period(raw["invoices"], "issued_at", q)


# ---------- список показателей ----------

@dataclass(frozen=True)
class Metric:
    title: str                          # как называется в ответе
    words: str                          # по каким словам код узнаёт показатель в вопросе
    also: str                           # какие ещё слова уместны рядом с ним; любое другое слово код переспросит
    needs: str                          # без чего не ответить: «период», «дата» или «сумма»
    hint: str                           # пояснение для модели
    view: str | None = None
    count: Callable | None = None
    none: str = "нет"                   # что сказать, когда записей нет и это проверенный факт
    term: str | None = None             # с каких слов начинается пункт глоссария


_APPROVE = r"соглас\w+|утвержд\w+|одобр\w+"
_WHO = "бы соглас утверж утверд одобр долж финдир финанс директор руковод отдел расход трат затрат лимит порог верси"

# Порядок важен: побеждает первый подошедший, поэтому узкие показатели стоят раньше широких.
METRICS = {
    "rule": Metric("Правило", r"как (?:счита|рассчит|определя)\w*|что (?:такое|значит|означает|входит|считается)|определени\w+|\bправил\w*"
                              r"|как\w+ (?:сейчас |теперь |был\w* )*(?:лимит|порог)\w*",
                   _WHO + " счита рассчит опред тако означ значит входит правил действ глоссар документ пункт выручк просроч задолж долг категор"
                          " платеж возврат счет отмен клиент", "дата",
                   "вопрос о самом правиле: что значит показатель, как он считается, какие действуют лимиты"),
    "approver": Metric("Кто согласует расход", _APPROVE, _WHO + " покуп закуп договор оплат", "сумма", "кто согласует один расход на сумму из вопроса"),
    "approvals": Metric("Расходы на согласование", _APPROVE, _WHO + " категор коммент", "период",
                        "какие расходы согласует финдиректор или руководитель отдела; порог суммы возьми из присланного пункта лимитов",
                        "v_expenses", count_approvals),
    "overdue": Metric("Просроченная задолженность", r"просроч\w+", "просроч долж долг задолж клиент счет отдел срок имею имеет оплат платеж", "дата",
                      "кто и сколько должен с просрочкой; дату в WHERE не пиши", "v_overdue", count_overdue,
                      "нет, никто не просрочил", "Просроченная задолженность"),
    "revenue": Metric("Выручка", r"выручк\w*", "выручк клиент отдел получ", "период", "выручка, возвраты в витрине уже с минусом",
                      "v_revenue", count_revenue, "платежей и возвратов нет", "Выручка"),
    "expenses": Metric("Расходы", r"расход\w*|\w*трат\w*", "расход трат потрат затрат отдел категор коммент денег деньг", "период",
                       "расходы списком или итогом", "v_expenses", count_expenses),
    "refunds": Metric("Возвраты", r"возврат\w*", "возврат клиент отдел счет", "период",
                      "только возвраты: в WHERE обязательно type = 'refund'", "v_payments", count_refunds),
    "payments": Metric("Платежи", r"платеж\w*|поступ\w+|\bоплат\w*", "платеж поступ оплат клиент отдел счет получ денег деньг", "период",
                       "только полученные платежи, без возвратов: в WHERE обязательно type = 'payment'", "v_payments", count_payments),
    "invoices": Metric("Счета", r"\bсчет\w*", "счет выстав оплач неоплач отмен частич статус клиент отдел срок", "период",
                       "выставленные счета; по статусу отбирай, только если он назван в вопросе", "v_invoices", count_invoices),
}

# Слова, которые похожи на показатель, но в глоссарии не определены. Подставить вместо них выручку значит выдумать.
UNDEFINED = re.compile(r"\b(?:заработ(?!н)|прибыл|доход|марж|рентабельн|оборот)\w*")
STATUS = (("partial", r"\bчастичн\w*(?: (?:не)?оплачен\w*)?|\bоплачен\w* частичн\w*"), ("unpaid", r"\bне ?оплачен\w*"),
          ("cancelled", r"\bотмен\w*"), ("paid", r"\bоплачен\w*"))


def by_words(q: Question) -> list[str]:
    """Показатели, слова которых есть в вопросе, первый главный. Пусто: код не узнал показатель и переспросит."""
    text = re.sub(r"(просроч\w+) (?:оплат|платеж)\w*", r"\1", simplify(q.text))       # «просрочили оплату» спрашивают про долг, а не про платежи
    found = [code for code, metric in METRICS.items() if re.search(metric.words, text)]
    if "approver" in found and not (q.amounts and re.search(r"\b(?:кто|кем|чь\w+|ли|нуж\w+|надо)\b", text)):
        found.remove("approver")
    return found


def add_filters(q: Question, code: str) -> None:
    """Уточнения, которые имеют смысл только у своего показателя."""
    text = simplify(q.text)
    if code == "approvals":
        q.filters["approver"] = [who for who, words in (("финдиректор", r"финдир|финансов\w+ директор"), ("руководитель отдела", r"руководител"))
                                 if re.search(words, text)]
    if code == "invoices":
        statuses = []
        for status, words in STATUS:        # найденное вынимается из текста: в «не оплачен» есть «оплачен»
            text, times = re.subn(words, " ", text)
            statuses += [status] * bool(times)
        if statuses:
            q.filters["status"] = statuses


def second_count(code: str, raw: dict, q: Question) -> list[dict]:
    """Строки показателя после всех условий вопроса. Условия читал код, модель о них не спрашивали."""
    facts = METRICS[code].count(raw, q)
    for column, wanted in q.filters.items():
        facts = [f for f in facts if f[column] in wanted]
    compare = {">": operator.gt, ">=": operator.ge, "<": operator.lt, "<=": operator.le}
    for sign, amount in q.conditions:
        facts = [f for f in facts if compare[sign](f["amount_kzt"], amount)]
    return facts
