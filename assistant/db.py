"""База. Файл открывается только на чтение, а SQL модели выполняется не на нём, а на копии в памяти.

В копию попадают только витрины и только строки роли: чужих отделов и IBAN там физически нет, поэтому обойти нечего.
Для второго счёта код отдельно читает сырые строки и фильтрует их по роли сам, без общих запросов с витринами.
"""
from __future__ import annotations

import os
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

from .metrics import VIEWS
from .question import mask_iban

DATA = Path(__file__).resolve().parent.parent / "data"
DB_FILE = DATA / "finance.db"

# Роли. Новая роль добавляется строкой: название и ограничена ли она своим отделом.
ROLES = {
    "cfo": ("Финдиректор", False),
    "head": ("Руководитель отдела", True),
}


@dataclass(frozen=True)     # после запуска роль не изменить: ни вопросом, ни ответом модели
class Role:
    title: str
    department_id: int | None = None
    department: str | None = None

    def sees(self, department_id: int | None) -> bool:
        return self.department_id is None or self.department_id == department_id


def build_db() -> None:
    """Создаёт базу из скрипта задания. Единственное место, где в файл базы пишут."""
    draft = DB_FILE.with_suffix(".tmp")
    draft.unlink(missing_ok=True)
    with closing(sqlite3.connect(draft)) as con:
        con.executescript((DATA / "schema.sql").read_text(encoding="utf-8"))
        con.commit()
    os.replace(draft, DB_FILE)


def open_source() -> sqlite3.Connection:
    if not DB_FILE.exists():
        raise FileNotFoundError(f"нет файла базы {DB_FILE.name}, создайте его: python run.py init")
    con = sqlite3.connect(DB_FILE.as_uri() + "?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    return con


def departments() -> dict[int, str]:
    with closing(open_source()) as con:
        return {r["id"]: r["name"] for r in con.execute("SELECT id, name FROM departments")}


def make_role(code: str, department: str | None = None) -> Role:
    """Роль из параметров запуска. Что-то не сошлось: отказ, а не права финдиректора."""
    if code not in ROLES:
        raise ValueError(f"нет роли «{code}», есть: {', '.join(ROLES)}")
    title, own_only = ROLES[code]
    if not own_only:
        if department:
            raise ValueError(f"роль «{title}» видит все отделы, отдел для неё не указывают")
        return Role(title)
    ids = [i for i, name in departments().items() if name == department]
    if len(ids) != 1:
        raise ValueError(f"для роли «{title}» нужен отдел из базы: {', '.join(departments().values())}")
    return Role(f"{title} «{department}»", ids[0], department)


# ---------- дорога 1: копия витрин для SQL модели ----------

def _only_reading(action, table, function, _database, _source) -> int:
    """Сторож SQLite: база сама спрашивает его при разборе запроса. Разрешено только перечисленное."""
    allowed = (action == sqlite3.SQLITE_SELECT
               or action == sqlite3.SQLITE_READ and table in VIEWS
               or action == sqlite3.SQLITE_FUNCTION and function in ("sum", "count"))
    return sqlite3.SQLITE_OK if allowed else sqlite3.SQLITE_DENY


def open_session(role: Role, report_date: str) -> sqlite3.Connection:
    """Новая база в памяти на каждый вопрос: витрины роли, дальше только чтение."""
    session = sqlite3.connect(":memory:")
    session.row_factory = sqlite3.Row
    with closing(open_source()) as source:
        for name, view in VIEWS.items():
            columns = ", ".join(view.columns)
            rows = source.execute(f"SELECT {columns} FROM ({view.sql}) WHERE :department IS NULL OR department_id = :department",
                                  {"department": role.department_id, "report_date": report_date})
            session.execute(f"CREATE TABLE {name} ({columns})")
            session.executemany(f"INSERT INTO {name} VALUES ({', '.join('?' * len(view.columns))})",
                                [[mask_iban(cell) if isinstance(cell, str) else cell for cell in row] for row in rows])
    session.commit()
    session.execute("PRAGMA query_only = ON")               # запись в саму копию тоже закрыта
    session.set_authorizer(_only_reading)
    session.set_progress_handler(lambda: 1, 5_000_000)      # слишком долгий запрос прерывается
    return session


def run(role: Role, report_date: str, sql: str) -> list[dict]:
    with closing(open_session(role, report_date)) as session:
        return [dict(row) for row in session.execute(sql)]


# ---------- дорога 2: сырые строки для второго счёта ----------

def load_raw(role: Role) -> dict[str, list[dict]]:
    with closing(open_source()) as con:
        def table(columns: str, name: str) -> list[dict]:
            return [{k: mask_iban(v) if isinstance(v, str) else v for k, v in dict(r).items()} for r in con.execute(f"SELECT {columns} FROM {name}")]
        clients = {r["id"]: r["name"] for r in table("id, name", "clients")}
        names = {r["id"]: r["name"] for r in table("id, name", "departments")}
        invoices = table("id AS invoice_id, client_id, department_id, issued_at, due_at, amount_kzt, status", "invoices")
        payments = table("invoice_id, paid_at, amount_kzt, type", "payments")
        expenses = table("department_id, spent_at, amount_kzt, category, comment", "expenses")
    for row in invoices + expenses:
        row["department"] = names.get(row["department_id"])
    for row in invoices:
        row["client"] = clients.get(row["client_id"])
    by_id = {i["invoice_id"]: i for i in invoices}
    for row in payments:        # отдел и клиент платежа берутся из его счёта
        row.update({k: by_id.get(row["invoice_id"], {}).get(k) for k in ("client", "department", "department_id")})
    return {"invoices": [i for i in invoices if role.sees(i["department_id"])],
            "payments": [p for p in payments if p["invoice_id"] in by_id and role.sees(p["department_id"])],
            "expenses": [e for e in expenses if role.sees(e["department_id"])],
            "orphans": [p for p in payments if p["invoice_id"] not in by_id]}


def span(raw: dict) -> tuple[str, str]:
    """Первая и последняя запись, доступные роли. За этими датами база пустая, и «записей нет» ничего не доказывает."""
    days = [r[column] for table, column in (("invoices", "issued_at"), ("payments", "paid_at"), ("expenses", "spent_at")) for r in raw[table]]
    return (min(days), max(days)) if days else ("9999-12-31", "0001-01-01")
