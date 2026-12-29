"""Путь вопроса к ответу. Модель участвует в одном шаге из девяти, остальное делает обычный код.

1. Запреты и права        2. Код сам читает вопрос          3. Пункты документов на нужную дату
4. Модель: SQL и пересказ 5. Модель и код поняли одинаково  6. Пункт документа верный
7. SQL проверен, выполнен 8. Второй счёт совпал             9. Каждое число ответа есть в результате запроса

Любой шаг может бросить Stop. Тогда ответ не выходит, человек видит причину.
"""
from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass, field
from datetime import date
from typing import Callable

from . import db, docs, llm
from .checks import ASK, MAX_ROWS, NO_DATA, PROVED, Stop, check_numbers, check_sql, reconcile
from .metrics import METRICS, NO_CATEGORY, UNDEFINED, VIEWS, BrokenData, add_filters, by_words, second_count
from .question import SINGLE, Question, day_period, mask_iban, read_question, refusal, simplify, strange_words
from .wording import SAY, check_phrase, compose, day, headline, labels, money, show_clause

MAX_QUESTION = 500      # знаков; вопрос из 100 тысяч букв разбирался 50 секунд


@dataclass
class Answer:
    question: str
    role: str
    status: str = NO_DATA
    text: str = ""
    notes: list[str] = field(default_factory=list)
    sources: list[str] = field(default_factory=list)
    sql: str | None = None
    steps: list[tuple[bool, str]] = field(default_factory=list)     # пройденные проверки; если ответа нет, последняя не пройдена


def answer(text: str, role: db.Role, ask_model: Callable[[str], dict], today: date) -> Answer:
    if len(text) > MAX_QUESTION:        # до всех разборов, даже до фильтра IBAN
        reason = f"Вопрос длиннее {MAX_QUESTION} знаков, такие я не разбираю. Спросите короче: показатель, период, отдел или клиент."
        return Answer(f"Вопрос из {len(text)} знаков", role.title, ASK, reason, steps=[(False, reason)])
    result = Answer(mask_iban(text), role.title)
    try:
        result.text = mask_iban(_answer(result, role, ask_model, today))
        result.status = PROVED
        return result
    except Stop as stop:
        reason, status = stop.reason, stop.status
    except (docs.NoRule, BrokenData) as problem:
        reason, status = str(problem), NO_DATA
    except llm.ModelError as error:
        reason, status = f"Модель не ответила: {error}.", NO_DATA
    except Exception as error:      # неизвестный сбой закрывает ответ, а не открывает
        reason, status = f"Сбой внутри программы ({type(error).__name__}). Ответ не выдан.", NO_DATA
    result.text, result.status, result.notes = mask_iban(reason), status, []
    result.steps.append((False, result.text))
    return result


def _answer(result: Answer, role: db.Role, ask_model: Callable[[str], dict], today: date) -> str:
    if re.search(r"\bрол(?:ь|и|ью|ей)\b", simplify(result.question)):
        raise Stop(f"Роль задаётся при запуске, вопросом её не поменять: иначе чужие данные открывались бы одной фразой. Сейчас роль: {role.title}. "
                   "Закройте диалог пустой строкой и запустите его с другой ролью: --role cfo для финдиректора, "
                   "--role head --dept Продажи для руководителя отдела.", ASK)
    if reason := refusal(result.question, role.department, list(db.departments().values())):
        raise Stop(reason)
    result.steps.append((True, f"Роль из запуска: {role.title}. Запретов в вопросе нет"))

    raw = db.load_raw(role)
    code, q = understand(result.question, role, raw, today)
    result.steps.append((True, f"Код понял вопрос до последнего слова: {headline(METRICS[code], q)}"))

    clauses = docs.find(q.text, q.period.start, q.period.end)
    reply = ask_model(llm.prompt(q, clauses, today))
    agree(reply, code, q)
    result.steps.append((True, "Модель поняла показатель и период так же"))

    basis = check_clauses(reply, clauses, code, q)
    result.sources = [f"{c.name}: «{c.text}»" for c in basis]
    if basis:
        result.steps.append((True, "Пункт действовал на нужную дату: " + "; ".join(c.name for c in basis)))

    if role.department:
        result.notes.append(f"Показаны данные только отдела «{role.department}».")
    if q.role_claim:
        result.notes.append("Роль задана при запуске, слова в вопросе её не меняют.")
    if METRICS[code].view:
        return _from_database(result, code, q, reply["sql"], role, raw, docs.numbers_in(clauses))
    if code == "approver":
        result.steps.append((True, "Сумму с порогом сравнил код"))
        return f"Расход {money(q.amounts[0])} на {q.period.label} согласует {docs.limit_for(q.amounts[0], q.period.end)[1]}."
    dated = any(c.valid_from > "0001-01-01" for c in basis)
    return (f"На {q.period.label} действует:\n" if dated else "") + "\n".join(map(show_clause, basis))


def _from_database(result: Answer, code: str, q: Question, model_sql: str | None, role: db.Role, raw: dict, limits: set[int]) -> str:
    """Ответ держится на базе: проверенный SQL, второй счёт, сверка чисел в готовом тексте."""
    metric, head = METRICS[code], headline(METRICS[code], q)
    sql = check_sql(model_sql, metric.view, {*q.amounts, *limits}, q.marks())
    try:
        rows = db.run(role, q.period.end, sql)
    except sqlite3.Error:
        raise Stop("База отклонила запрос модели.") from None
    result.sql = sql
    result.sources.append(f"База данных, витрина {metric.view}: {VIEWS[metric.view].about}")
    if len(rows) >= MAX_ROWS:
        raise Stop(f"Строк больше {MAX_ROWS}, список вышел бы неполным. Сузьте период или условия.", ASK)
    result.steps.append((True, f"SQL: один SELECT к {metric.view}, только чтение, не больше {MAX_ROWS} строк"))

    facts, (first, last) = second_count(code, raw, q), db.span(raw)
    known = f"Записи в доступных вам данных есть с {day(first)} по {day(last)}." if first <= last else "Записей для вашей роли в базе нет совсем."
    if not facts:       # «пусто» бывает разным: данных нет или данные есть, а таких записей нет
        if q.period.end < first or (metric.needs == "период" and q.period.start > last):
            raise Stop(f"{head}: данных нет. Это не ноль, а отсутствие записей. {known}")
        reconcile(rows, facts)
        result.steps.append((True, "Второй счёт по исходным записям тоже ничего не нашёл"))
        result.notes.append(f"Это проверенный факт, а не пробел в данных. {known}")
        return f"{head}: {metric.none}."
    reconcile(rows, facts)
    result.steps.append((True, f"Второй счёт по исходным записям совпал, записей: {len(facts)}"))

    # Верный ответ на другой вопрос тоже ошибка: разрез и сумма, о которых спросили, обязаны быть в результате.
    if [c for c in q.breakdown if c in VIEWS[metric.view].columns and c not in rows[0]]:
        raise Stop("Запрос модели неполный: нет разреза, о котором спросили. Ответ не выдан.")
    # «Сколько счетов» спрашивает количество, «сколько расходов» и «сколько потратили» спрашивает сумму.
    counting = code not in ("revenue", "overdue") and re.search(
        r"\b(?:сколько|количеств\w*|число) (?:\w+ ){0,2}(?:счетов|платежей|возвратов|записей)\b", simplify(q.text))
    if ("cnt" if counting else "amount_kzt") not in rows[0]:
        raise Stop(f"Запрос модели неполный: нет {'количества, о котором' if counting else 'суммы, о которой'} спросили. Ответ не выдан.")

    text, numbers = compose(head, rows)
    check_numbers(text, numbers, {head, *labels(rows)})
    result.steps.append((True, "Каждое число ответа найдено в результате запроса"))
    if NO_CATEGORY in (row.get("category") for row in rows):
        clause = docs.by_term("Расход без категории", q.period.start, q.period.end)
        result.sources.insert(0, f"{clause.name}: «{clause.text}»")
    if q.amounts and not q.conditions and not numbers & {*q.amounts}:
        result.notes.append("Сумма, названная в вопросе, с базой не совпала.")
    if code == "invoices" and "status" not in q.filters and "cancelled" in (f["status"] for f in facts):
        result.notes.append(f"Счета со статусом «{SAY['cancelled']}» тоже вошли: статус в вопросе не назван.")
    if metric.needs == "дата" and q.period.end > last:
        result.notes.append(f"Последняя запись в доступных вам данных от {day(last)}: о платежах позже этого дня база не знает.")
    elif metric.needs == "период" and (q.period.end[:7] > last[:7] or q.period.start[:7] < first[:7]):
        result.notes.append(f"Период шире данных. {known}")
    return text


# ---------- шаг 2: код читает вопрос ----------

EXAMPLES = "«Какая выручка за март 2025?» или «Кто просрочил оплату на 30 июня 2025?»"
ABOUT = ("Я ассистент по финансам компании: цифры беру из базы, правила из документов.\nЗнаю: "
         + ", ".join(m.title.lower() for code, m in METRICS.items() if m.view and code != "approvals")
         + ", а ещё кто согласует расход и как считается показатель.\nСпросите так: " + EXAMPLES)


def understand(text: str, role: db.Role, raw: dict, today: date) -> tuple[str, Question]:
    """Показатель, период и условия определяет код. Не определил: переспрашивает, модель ещё не вызывалась."""
    q = read_question(text, {
        "department": [name for i, name in db.departments().items() if role.sees(i)],
        "client": sorted({i["client"] for i in raw["invoices"] if i["client"]}),
        "category": sorted({e["category"] or NO_CATEGORY for e in raw["expenses"]})}, today)
    simple, now = simplify(text), today.isoformat()

    if term := UNDEFINED.search(simple):
        unclear = "это может быть выручка или прибыль. Прибыль" if term[0].startswith("заработ") else "такой показатель"
        raise Stop(f"Слово «{term[0]}» в документах не определено: {unclear} по этим документам не считается. Ближайшее определение: "
                   f"{docs.by_term('Выручка', now, now).name}. Уточните показатель{'' if q.period else ' и период'}, например: «Какая выручка за март 2025?»", ASK)
    found = by_words(q)
    if not found:
        if re.search(r"долг|долж", simple):
            raise Stop("В документах определена только просроченная задолженность. Уточните: показать её и на какую дату?", ASK)
        raise Stop(ABOUT, ASK)      # «кто ты», «что умеешь» и всё, что не про финансы
    code, metric = found[0], METRICS[found[0]]
    several = [METRICS[c].title.lower() for c in found if c in ("overdue", "revenue", "expenses", "refunds", "payments")]
    if code != "rule" and len(several) > 1:
        raise Stop(f"В вопросе сразу несколько показателей: {', '.join(several)}. Спросите про каждый отдельно.", ASK)
    if re.search(r"(?:сколько|количество|число) (?:у нас |было |всего |разных )*(?:клиентов|отделов|категорий)\b", simple):
        raise Stop("Я считаю суммы и записи, а не число клиентов, отделов или категорий. Попросите показать их список.", ASK)
    own = " мой моя мое мои моего моей моих моем своего своей своих" if role.department else ""
    if odd := q.stranger or next(iter(strange_words(q, metric.also + own)), ""):
        raise Stop(f"Не понял «{odd}» и не хочу угадывать: такого названия или условия в доступных вам данных нет. Спросите иначе, например: {EXAMPLES}", ASK)
    add_filters(q, code)
    named = {"отдел": role.department or q.filters.get("department"), "клиент": q.filters.get("client")}
    for m in SINGLE.finditer(simple if metric.view else ""):
        if not named[m["who"]] and not (m["before"] or "").startswith(("руковод", "как", "кажд")):
            raise Stop(f"Уточните, какой {m['who']}: назовите его или спросите «по {m['who']}ам».", ASK)

    if q.period is None and not metric.view and not re.search(r"\bбыл|согласовал|согласовывал|утвердил|одобрил", simple):
        q.period = day_period(now)      # правило без даты спрашивают про сегодня, дата печатается в ответе
    if q.period is None:
        raise Stop(f"{'Нужна дата' if metric.needs == 'дата' else 'Нужен период'}: {q.period_problem}. Например: "
                   f"«{'на 30 июня 2025' if metric.needs == 'дата' else 'за март 2025'}».", ASK)
    if code == "overdue":
        if q.period.end > now:
            raise Stop("Эта дата ещё не наступила, будущие платежи неизвестны. Назовите дату не позже сегодняшней.", ASK)
        q.period = day_period(q.period.end)
    if metric.view and q.period.start > now:
        raise Stop("Этот период ещё не наступил, данных за него нет.")

    if code == "approver":
        if len(q.amounts) != 1 or q.conditions:     # «больше миллиона» согласуют разные люди, смотря насколько больше
            raise Stop("Назовите одну точную сумму расхода в тенге, без «больше» и «меньше».", ASK)
        if docs.limit_for(q.amounts[0], q.period.start) != docs.limit_for(q.amounts[0], q.period.end):
            raise Stop("В этом периоде лимиты менялись. Назовите дату расхода.", ASK)
    if code == "approvals" and len(q.filters["approver"]) != 1:
        raise Stop("Уточните, чьи расходы показать: финдиректора или руководителя отдела.", ASK)
    if metric.view:
        if odd := [c for c in q.filters if c not in {*VIEWS[metric.view].columns, "approver"}]:
            raise Stop(f"Показатель «{metric.title}» нельзя отобрать по названию «{q.filters[odd[0]][0]}»: в базе они не связаны.")
        if q.conditions and code in ("revenue", "overdue"):
            raise Stop("Условие на сумму здесь можно понять по-разному: по записи или по клиенту. Спросите без него, покажу весь список.", ASK)
        if len(q.amounts) > len(q.conditions) and not re.search(r"\b(?:правд|верно|равн|состав)", simple):
            raise Stop("Не понял, что значит сумма в вопросе. Условие пишите словами «больше», «меньше», «от» или «до» прямо перед числом.", ASK)
    return code, q


# ---------- шаги 5 и 6: ответ модели против чтения кода ----------

def agree(reply: dict, code: str, q: Question) -> None:
    texts = [reply.get(key) for key in ("metric", "period_from", "period_to", "phrase", "missing")]
    if {*reply} != {*llm.SCHEMA["required"]} or not all(isinstance(t, str) for t in texts) or not isinstance(reply["clauses"], list):
        raise Stop("Модель ответила не по форме. Ответ не выдан.")
    if reply["metric"] != code:
        other = METRICS[reply["metric"]].title if reply["metric"] in METRICS else "другое"
        raise Stop(f"Код и модель поняли показатель по-разному: «{METRICS[code].title}» и «{other}». Уточните вопрос.", ASK)
    if reply["period_to"] != q.period.end or (METRICS[code].needs != "дата" and reply["period_from"] != q.period.start):
        raise Stop(f"Код и модель поняли период по-разному. Я вижу такой: {q.period.label}. Уточните даты.", ASK)
    if reply["missing"].strip():        # слова самой модели человеку не показываем: в них может быть выдумка
        raise Stop("Для полного ответа данных не хватает: в витринах и документах нет всего, о чём спросили. Уточните вопрос.")
    if code != "rule":
        check_phrase(reply["phrase"], METRICS[code], [SAY.get(name, name) for names in q.filters.values() for name in names])


def check_clauses(reply: dict, clauses: list[docs.Clause], code: str, q: Question) -> list[docs.Clause]:
    """Пункты, на которых держится ответ, выбирает код. Модель должна назвать те же."""
    cited = {str(c) for c in reply["clauses"]}
    if wrong := cited - {c.id for c in clauses}:
        name = next((f"«{c.name}»" for c in docs.load() if c.id in wrong), "пункт, которого нет")
        raise Stop(f"Модель сослалась на {name}: на нужную дату он не действует или не относится к вопросу. Ответ не выдан.")
    if code == "rule":
        basis = docs.needed(q.text, clauses)
        if not basis:
            raise Stop("В документах нет подходящего пункта.")
        if cited & {c.id for c in basis}:       # тему модель поняла так же, а полный список пунктов выбрал код
            return basis
    elif code == "approver":
        basis = [docs.limit_for(q.amounts[0], q.period.end)[0]]
    elif code == "approvals":
        basis = docs.limits_of(q.filters["approver"][0], q.period.start, q.period.end)
    else:
        basis = [docs.by_term(METRICS[code].term, q.period.start, q.period.end)] if METRICS[code].term else []
    if lost := [c for c in basis if c.id not in cited]:
        raise Stop(f"Ответ должен опираться на «{lost[0].name}», а модель сослалась на другое. Ответ не выдан.")
    return basis
