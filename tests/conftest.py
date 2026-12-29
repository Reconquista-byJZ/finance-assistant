"""Общее для тестов: своя база на каждый тест и модель-заглушка. Ключ API и сеть тестам не нужны, от часов они не зависят."""
import shutil
import sqlite3
import sys
from contextlib import closing
from datetime import date
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from assistant import db, pipeline  # noqa: E402

TODAY = date(2026, 12, 29)


@pytest.fixture(scope="session")
def sample(tmp_path_factory):
    """База из скрипта задания, собранная один раз на все тесты."""
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(db, "DB_FILE", tmp_path_factory.mktemp("sample") / "test.db")
        db.build_db()
        return db.DB_FILE


@pytest.fixture(autouse=True)
def base(sample, tmp_path, monkeypatch):
    """Копия базы на каждый тест. Возвращает функцию для правок: рабочий файл тесты не трогают."""
    monkeypatch.setattr(db, "DB_FILE", Path(shutil.copy(sample, tmp_path)))

    def change(*statements: str) -> None:
        with closing(sqlite3.connect(db.DB_FILE)) as con:
            for statement in statements:
                con.execute(statement)
            con.commit()
    return change


def reply(sql="SELECT SUM(amount_kzt) AS amount_kzt FROM v_revenue WHERE month = '2025-03'", phrase="Выручка за {period}: {total}",
          metric="revenue", start="2025-03-01", end="2025-03-31", clauses=("glossary#1",), missing="") -> dict:
    """Ответ модели. По умолчанию честный ответ на первый вопрос, тест портит в нём что-то одно."""
    return {"metric": metric, "period_from": start, "period_to": end, "sql": sql, "phrase": phrase, "clauses": list(clauses), "missing": missing}


def ask(text="Какая выручка за март 2025?", role="cfo", dept=None, today=TODAY, **fields) -> pipeline.Answer:
    """Вопрос через весь путь с моделью-заглушкой."""
    return pipeline.answer(text, db.make_role(role, dept), lambda user: reply(**fields), today)
