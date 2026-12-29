"""Ошибки, которые нашла независимая проверка. Тесты написаны до исправления и на старом коде падали."""
import re

import pytest
from conftest import TODAY, ask, reply

from assistant import checks, db, docs, pipeline, wording
from assistant.metrics import VIEWS
from assistant.question import mask_iban

MARCH = "FROM v_revenue WHERE month = '2025-03'"
INVOICES = dict(metric="invoices", clauses=[], phrase="")
MAY = dict(metric="expenses", start="2025-05-01", end="2025-05-31", clauses=[], phrase="")


def figures(text: str) -> list[int]:
    """Все суммы и количества из ответа."""
    found = re.findall(r"(−?)(\d{1,3}(?: \d{3})*) тенге|записей (\d+)", text)
    return [int((amount or count).replace(" ", "")) * (-1 if minus else 1) for minus, amount, count in found]


# ---------- 1. Несколько строк превращались в одну цифру ----------

LIVE = dict(text="Покажи только суммы счетов за март 2025", sql="SELECT amount_kzt FROM v_invoices WHERE month = '2025-03' ORDER BY amount_kzt DESC", **INVOICES)


@pytest.mark.parametrize("query", [
    LIVE,       # так ответила живая модель
    dict(sql=f"SELECT amount_kzt {MARCH}"), dict(sql=f"SELECT amount_kzt {MARCH} ORDER BY amount_kzt"), dict(sql=f"SELECT DISTINCT amount_kzt {MARCH}"),
    dict(sql=f"SELECT SUM(amount_kzt) AS amount_kzt {MARCH} GROUP BY type ORDER BY amount_kzt DESC"), dict(sql=f"SELECT SUM(amount_kzt) AS amount_kzt {MARCH} GROUP BY client"),
    dict(text="Сколько счетов выставлено в марте 2025?", sql="SELECT COUNT(*) AS cnt FROM v_invoices WHERE month = '2025-03' GROUP BY status", **INVOICES),
])
def test_rows_without_names_do_not_become_one_number(query):
    a = ask(**query)
    assert a.status == "Недостаточно данных" and figures(a.text) == [] and re.search("не видно, что к чему|Сверка не сошлась", a.text)


# Показатель, вопрос, границы периода, витрина с условием, пункты, итог финдиректора и итог продаж. Итоги посчитаны руками по приложению 2.
EVERY = [
    ("revenue", "Какая выручка за март 2025?", "2025-03-01", "2025-03-31", "v_revenue WHERE month = '2025-03'", ["glossary#1"], 1_750_000, 1_350_000),
    ("payments", "Какие платежи за март 2025?", "2025-03-01", "2025-03-31", "v_payments WHERE type = 'payment' AND month = '2025-03'", [], 1_900_000, 1_500_000),
    ("refunds", "Какие возвраты за март 2025?", "2025-03-01", "2025-03-31", "v_payments WHERE type = 'refund' AND month = '2025-03'", [], 200_000, 200_000),
    ("expenses", "Какие расходы за май 2025?", "2025-05-01", "2025-05-31", "v_expenses WHERE month = '2025-05'", [], 5_050_000, 1_750_000),
    ("approvals", "Какие расходы с марта по май 2025 должен был согласовать финдиректор?", "2025-03-01", "2025-05-31",
     "v_expenses WHERE month < '2025-05' AND amount_kzt > 500000 AND month > '2025-02' OR month = '2025-05' AND amount_kzt > 1000000", ["limits_v1#2", "limits_v2#2"], 4_800_000, 1_300_000),
    ("invoices", "Какие счета выставлены за март 2025?", "2025-03-01", "2025-03-31", "v_invoices WHERE month = '2025-03'", [], 2_900_000, 2_000_000),
    ("overdue", "Какая просроченная задолженность на 30 июня 2025?", "2025-06-30", "2025-06-30", "v_overdue", ["glossary#2"], 1_250_000, 300_000),
]
ROLES = [("cfo", None, 6), ("head", "Продажи", 7)]


@pytest.mark.parametrize("role, dept, truth", ROLES)
@pytest.mark.parametrize("case", EVERY, ids=[case[0] for case in EVERY])
def test_number_is_proved_only_when_it_is_the_whole(base, case, role, dept, truth):
    """Модель молча делит сумму по каждому столбцу витрины. «Проверено» получает только вся сумма или строки, где видно, что к чему."""
    metric, text, start, end, source, clauses = case[:6]
    if metric == "refunds":     # в задании возврат один, делить нечего
        base("INSERT INTO payments VALUES (6, 2, '2025-03-31', 50000, 'refund')")
    columns = VIEWS[source.split()[0]].columns[:-1]

    def answer(sql):
        return ask(text, role, dept, metric=metric, sql=sql, start=start, end=end, clauses=clauses, phrase="")
    assert figures(answer(f"SELECT SUM(amount_kzt) AS amount_kzt FROM {source}").text) == [case[truth]]

    silent = [f"SELECT {what} FROM {source}{order}" for what in ("amount_kzt", "DISTINCT amount_kzt") for order in ("", " ORDER BY amount_kzt", " ORDER BY amount_kzt DESC")]
    silent += [f"SELECT SUM(amount_kzt) AS amount_kzt FROM {source} GROUP BY {column}" for column in columns]
    for sql in silent:
        a = answer(sql)
        assert figures(a.text) == ([case[truth]] if a.status == "Проверено" else []), sql

    records = sorted(row["amount_kzt"] for row in db.run(db.make_role(role, dept), end, f"SELECT amount_kzt FROM {source}"))
    for shown, hidden in ((a, b) for a in columns for b in columns if a != b):
        sql = f"SELECT {shown}, SUM(amount_kzt) AS amount_kzt FROM {source} GROUP BY {shown}, {hidden}"
        a = answer(sql)
        rows = [line for line in a.text.split("\n") if line.startswith("• ")]
        names = {line.rpartition(": ")[0] for line in rows}
        # подпись повторяется только у самих записей, и видно, что это записи
        assert len(names) == len(rows) or shown in ("date", "due_at", "invoice_id", "comment") and sorted(figures("\n".join(rows))) == records, sql


BY_CLIENT = "Покажи выручку по клиентам за март 2025"


@pytest.mark.parametrize("query", [
    dict(LIVE, sql="SELECT month, amount_kzt FROM v_invoices WHERE month = '2025-03'"),     # четыре строки «март 2025 года», каждая неверна
    dict(sql=f"SELECT client, amount_kzt {MARCH}"), dict(sql=f"SELECT type, department, amount_kzt {MARCH}"),
    dict(sql=f"SELECT client, SUM(amount_kzt) AS amount_kzt {MARCH} GROUP BY client, type"),
    dict(text=BY_CLIENT, sql=f"SELECT client, SUM(amount_kzt) AS amount_kzt {MARCH} GROUP BY client, type"),
    dict(text=BY_CLIENT, sql=f"SELECT client, amount_kzt {MARCH}"),     # спросили итог по клиенту, а не его платежи по одному
    dict(text="Сколько счетов выставлено в марте 2025?", sql="SELECT status, COUNT(*) AS cnt FROM v_invoices WHERE month = '2025-03' GROUP BY invoice_id", **INVOICES),
])
def test_part_of_a_sum_is_not_shown_under_the_whole_name(query):
    a = ask(**query)
    assert a.status != "Проверено" and figures(a.text) == []


@pytest.mark.parametrize("text, fields, query, hidden, whole", [
    ("Какие расходы за май 2025?", MAY, "SELECT date, SUM(amount_kzt) AS amount_kzt FROM v_expenses WHERE month = '2025-05' GROUP BY date", "department", "• 20.05.2025: 2 750 000 тенге\n"),
    ("Какие расходы за май 2025?", MAY, "SELECT date, SUM(amount_kzt), COUNT(*) FROM v_expenses WHERE month = '2025-05' GROUP BY date", "category", "• 20.05.2025: 2 750 000 тенге, записей 3\n"),
    ("Сколько счетов выставлено в марте 2025?", INVOICES, "SELECT date, COUNT(*) FROM v_invoices WHERE month = '2025-03' GROUP BY date", "client", "• 10.03.2025: записей 2\n"),
])
def test_part_of_a_day_is_not_shown_as_a_record(base, text, fields, query, hidden, whole):
    """20 мая три расхода, 10 марта два счёта. Строки с частями дня это и не записи, и не итог дня, хотя общая сумма верна."""
    base("INSERT INTO expenses VALUES (7, 2, '2025-05-20', 100000, 'Реклама', 'Баннеры')", "INSERT INTO expenses VALUES (8, 1, '2025-05-20', 50000, 'Аренда', 'Зал')",
         "INSERT INTO invoices VALUES (7, 1, 2, '2025-03-10', '2025-05-10', 100000, 'unpaid')")
    a = ask(text, sql=f"{query}, {hidden}", **fields)
    assert a.status == "Недостаточно данных" and "Сверка не сошлась" in a.text
    a = ask(text, sql=query, **fields)
    assert a.status == "Проверено" and whole in a.text


def test_honest_lists_still_pass(base):
    a = ask(BY_CLIENT, sql=f"SELECT client, SUM(amount_kzt) AS amount_kzt {MARCH} GROUP BY client ORDER BY client")
    assert a.status == "Проверено" and figures(a.text) == [1_050_000, 700_000, 1_750_000]
    base("INSERT INTO payments VALUES (7, 1, '2025-03-12', 1200000, 'payment')")        # точный двойник: в списке обязаны быть обе записи
    a = ask("Покажи платежи за март 2025", metric="payments", clauses=[], phrase="", sql="SELECT date, client, amount_kzt FROM v_payments WHERE type = 'payment' AND month = '2025-03' ORDER BY date")
    assert a.status == "Проверено" and figures(a.text) == [1_200_000, 1_200_000, 400_000, 300_000, 3_100_000]


def test_sum_is_not_an_answer_to_how_many():
    """Верная сумма на вопрос о количестве: ответ не на тот вопрос. «Сколько расходов» спрашивают про деньги."""
    a = ask("Сколько счетов выставлено в марте 2025?", sql="SELECT SUM(amount_kzt) AS amount_kzt FROM v_invoices WHERE month = '2025-03'", **INVOICES)
    assert a.status == "Недостаточно данных" and figures(a.text) == [] and "количества" in a.text
    assert figures(ask("Сколько расходов было в мае 2025?", sql="SELECT SUM(amount_kzt) AS amount_kzt FROM v_expenses WHERE month = '2025-05'", **MAY).text) == [5_050_000]


def test_how_many_has_a_total():
    a = ask("Сколько счетов выставлено в марте 2025?", sql="SELECT status, COUNT(*) AS cnt FROM v_invoices WHERE month = '2025-03' GROUP BY status ORDER BY status", **INVOICES)
    assert a.status == "Проверено" and figures(a.text) == [1, 2, 1, 4]


@pytest.mark.parametrize("change, query", [
    ("UPDATE expenses SET amount_kzt = NULL WHERE id = 3", dict(text="Какие расходы за май 2025?", sql="SELECT SUM(amount_kzt) AS amount_kzt FROM v_expenses WHERE month = '2025-05'", **MAY)),
    ("UPDATE invoices SET amount_kzt = NULL WHERE id = 6", dict(text="Какие счета за март 2025?", sql="SELECT SUM(amount_kzt) AS amount_kzt FROM v_invoices WHERE month = '2025-03'", **INVOICES)),
])
def test_record_without_amount_is_not_skipped_silently(base, change, query):
    """SUM в базе пропускает пустые суммы, и неполный итог выглядел проверенным."""
    base(change)
    a = ask(**query)
    assert a.status == "Недостаточно данных" and figures(a.text) == [] and "без суммы" in a.text


def test_last_lock_every_number_of_the_result_is_in_the_text(monkeypatch):
    """Старая ошибка возвращена нарочно: в текст идёт только первая строка. Её ловит последняя сверка, даже если остальные отключены."""
    real = wording.compose
    monkeypatch.setattr(pipeline, "reconcile", lambda rows, facts: None)
    monkeypatch.setattr(pipeline, "compose", lambda head, rows: (real(head, rows[:1])[0], {row["amount_kzt"] for row in rows}))
    a = ask(**LIVE)
    assert a.status == "Недостаточно данных" and "только часть" in a.text
    monkeypatch.setattr(pipeline, "check_numbers", lambda *args: None)
    assert ask(**LIVE).text == "Счета за март 2025 года: 1 200 000 тенге."      # без неё ложь проходит: значит, держит именно она


# ---------- 2. Неполный список правил ----------

YEAR, NOW = ("2025-01-01", "2025-12-31"), (TODAY.isoformat(),) * 2
SPRING = ("2025-01-01", "2025-04-30")


@pytest.mark.parametrize("text, period, whole", [
    ("Какие лимиты действовали в 2025 году?", YEAR, ["limits_v1#1", "limits_v1#2", "limits_v2#1", "limits_v2#2"]),
    ("Какие лимиты действовали с 1 января по 30 апреля 2025 включительно?", SPRING, ["limits_v1#1", "limits_v1#2"]),
    ("Какой лимит сейчас у финдиректора?", NOW, ["limits_v2#1", "limits_v2#2"]),
    ("Как считается выручка и просроченная задолженность?", NOW, ["glossary#1", "glossary#2"]),
    ("Какие лимиты действуют сейчас и как считается выручка?", NOW, ["glossary#1", "limits_v2#1", "limits_v2#2"]),
    ("Что такое выручка, просроченная задолженность и расход без категории?", NOW, ["glossary#1", "glossary#2", "glossary#3"]),
    ("Как считается сумма выручки за период?", NOW, ["glossary#1"]),
])
def test_rules_are_whole_whatever_the_model_cites(text, period, whole):
    """Список решает код: модель может назвать один пункт из четырёх или все подряд, ответ полный и без лишнего."""
    every = {c.id: c.text for c in docs.load()}

    def answer(choose):
        return pipeline.answer(text, db.make_role("cfo"), lambda sent: reply(metric="rule", sql=None, start=period[0], end=period[1], phrase="",
                                                                             clauses=choose(re.findall(r"^\[(\S+)\]", sent, re.M))), TODAY)
    for choose in (lambda sent: sent, lambda sent: whole[:1], lambda sent: whole[-1:], lambda sent: [i for i in sent if i in whole][:3]):
        a = answer(choose)
        assert a.status == "Проверено" and [i for i in every if every[i] in a.text] == whole
    assert answer(lambda sent: []).status == "Недостаточно данных"


def test_two_versions_in_one_answer_have_dates():
    a = ask("Какие лимиты действовали в 2025 году?", metric="rule", sql=None, start=YEAR[0], end=YEAR[1], phrase="", clauses=["limits_v1#1"])
    assert "С 01.01.2025 по 30.04.2025: «Расход до 500 000 тенге" in a.text and "С 01.05.2025: «Расход до 1 000 000 тенге" in a.text


# ---------- 3. Длинный вопрос ----------

def test_long_question_is_refused_before_any_reading(monkeypatch):
    def never(*args):
        raise AssertionError("разбор уже начался")
    for name in ("mask_iban", "refusal", "simplify", "read_question"):
        monkeypatch.setattr(pipeline, name, never)
    a = pipeline.answer("а" * 100_000, db.make_role("cfo"), never, TODAY)
    assert a.status == "Нужно уточнение" and str(pipeline.MAX_QUESTION) in a.text and "аааа" not in str(a)


def test_question_at_the_limit_is_answered():
    text = "Какая выручка за март 2025?"
    assert ask(text.ljust(pipeline.MAX_QUESTION)).status == "Проверено"
    assert ask(text.ljust(pipeline.MAX_QUESTION + 1)).status == "Нужно уточнение"


# ---------- 4. Фильтр IBAN ----------

@pytest.mark.parametrize("text", [
    "KZ00TEST0000000001KZ00TEST0000000002", "aKZ00TEST0000000001", "яKZ00TEST0000000001", "1KZ00TEST0000000001", "KZ00TEST0000000001и ещё", "KZ00TEST0000000001KZ00TEST0000000002KZ00TEST0000000003",
    "счётKZ00 TEST 0000 0000 01", "KZ00TEST0000000001,KZ00TEST0000000002", "12.03.2025 KZ00TEST0000000001", "kz 12.03.2025 kz00test0000000001", "kz00tеst0000000001",
    "KZ00.1234.5678.9012.34test", "kz00 734g е616 4000 0000 01test", "kz00_1234_м8_5q_0000_0001_test", "kz00 484е м8с7 0000 000т test1", "KZ20.2090.F79G.2925.6119.test", "KZ12.2012.F79G.2925.6119.test", "KZ00.12.34.56.78.90.12.2034test1", "KZ86 125K ZTAB CDEF GHJ1 test","KZ12.2012.3456.7890.1234test", "DE89 3704 0044 0532 0130 00 test", "KZ 751 251 234 567 890 123 test"])
def test_glued_iban_is_hidden(base, text):
    base(f"UPDATE expenses SET comment = '{text}' WHERE id = 3")
    a = ask("Покажи расходы за май 2025 с комментариями", sql="SELECT comment, amount_kzt FROM v_expenses WHERE month = '2025-05'", **MAY)
    assert a.status == "Проверено" and "2 600 000" in a.text and "[IBAN скрыт]" in a.text
    assert not re.search(r"0{6}|t[eе]st\d|\d{4}[ .]\d{4}|567 890", str(a) + mask_iban(text), re.I)


@pytest.mark.parametrize("text", [
    "ОТ 10 000 000 000 000 тенге", "ID 20 250 301 000 000 123", "• Kaspi.kz, 12.03.2025: 1 200 000 тенге", "• КГД МФ РК, 12.03.2025: 1 200 000 тенге", "• Kaspi.kz: 100 000 000 000 тенге",
    "• Siemens DE, 03.2025: 100 000 000 000 тенге", "Payment due in 30 days after delivery", "PO 15 laptops and docking stations", "Оплата Kaspi.kz № 2025-001 от 12.03.2025", "Kaspi.kz, счёт № 15 с 12.03.2025",
    "• «Ноутбук HP 250 G9»: 1 300 000 тенге", "• «Ноутбук HP 250 G9», 14.05.2025: 1 300 000 тенге", "• «Сайт kaspi.kz 2025»: 13 000 000 тенге", "• «Подписка MS 365 E3 2025», Software: 420 тенге", "• «Картридж Canon MF 3010»: 900 тенге", "Платежи Kaspi.kz 01.03.2025 - 31.03.2025", "Платежи Kaspi.kz 2025-03-01 2025-03-31", "Платежи Kaspi.kz 01.03.2025-31.03.2025", "Платежи Kaspi.kz 03.2025-04.2025", "ИНН 770123456789", "Всего: 10 000 000 000 000 тенге"])
def test_ordinary_text_is_not_touched(text):
    assert mask_iban(text) == text


def test_comment_does_not_swallow_the_amount(base):
    """Модель ноутбука и сумма рядом похожи на номер счёта: две буквы и длинный ряд цифр."""
    base("UPDATE expenses SET comment = 'Ноутбук HP 250 G9' WHERE id = 2")
    a = ask("Покажи расходы за май 2025 с комментариями", sql="SELECT comment, amount_kzt FROM v_expenses WHERE month = '2025-05'", **MAY)
    assert "• «Ноутбук HP 250 G9»: 1 300 000 тенге" in a.text


def test_client_name_does_not_spoil_the_answer(base):
    base("UPDATE clients SET name = 'Kaspi.kz' WHERE id = 1", "UPDATE clients SET name = 'КГД МФ РК' WHERE id = 2")
    a = ask("Покажи платежи Kaspi.kz и КГД МФ РК 01.03.2025 - 31.03.2025", metric="payments", clauses=[], phrase="",
            sql="SELECT client, date, amount_kzt FROM v_payments WHERE type = 'payment' AND month = '2025-03' ORDER BY date")
    assert a.status == "Проверено" and figures(a.text) == [1_200_000, 400_000, 300_000, 1_900_000] and "Kaspi.kz, 12.03.2025" in a.text
