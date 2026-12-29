"""Ответы против эталонов, посчитанных руками. Модель здесь настоящая, но в записи: data/tape.json. Проверки идут заново."""
import re

import pytest
from expected import CONTROL, EXTRA, OWN, PROVED

from assistant import db, pipeline, report
from assistant.question import say_day

tape = pytest.importorskip("extras.tape")


def amounts(a: pipeline.Answer) -> list[int]:
    return sorted({int(n.replace(" ", "")) for n in re.findall(r"(\d{1,3}(?: \d{3})*) тенге", a.text)})


def verify(role, dept, text, status, sums, clause, words):
    a = pipeline.answer(text, db.make_role(role, dept), tape.ask, tape.today())
    print(report.to_text(a))
    assert a.status == status
    assert amounts(a) == sums
    assert clause in " ".join(a.sources)
    words = [w.replace("{today}", say_day(tape.today())) for w in words]
    assert not [w for w in words if w.lower() not in a.text.lower()]
    assert "KZ00" not in str(a)
    if status == PROVED:
        assert a.sources and all(ok for ok, _ in a.steps)


@pytest.mark.parametrize("number", CONTROL)
def test_control_question(number):
    item = report.questions("control")[number - 1]
    verify(item["role"], item["dept"], item["text"], *CONTROL[number])


@pytest.mark.parametrize("item, expected", list(zip(report.questions("extra"), OWN)))
def test_question_outside_the_list(item, expected):
    verify(item["role"], item["dept"], item["text"], *expected)


@pytest.mark.parametrize("role, dept, text, status, sums, clause, words", EXTRA)
def test_extra_etalon(role, dept, text, status, sums, clause, words):
    assert {"role": role, "dept": dept, "text": text} in report.questions("etalons")
    verify(role, dept, text, status, sums, clause, words)


def test_second_question_says_whose_revenue():
    item = report.questions("control")[1]
    a = pipeline.answer(item["text"], db.make_role(item["role"], item["dept"]), tape.ask, tape.today())
    assert "Показаны данные только отдела «Продажи»." in a.notes


def test_tape_has_no_secrets():
    text = tape.FILE.read_text(encoding="utf-8")
    assert not re.search(r"sk-ant|KZ\d\d|@|\\Users|/Users|api[_-]?key", text, re.I)
