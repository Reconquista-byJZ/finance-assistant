"""Чтение вопроса кодом, без модели: период, суммы, названия, запреты.

Показатель, период и отдел определяет код, а не модель. Чего код не разобрал, он не угадывает, а переспрашивает:
каждое слово вопроса должно быть ему понятно, иначе статуса «Проверено» не будет.
"""
from __future__ import annotations

import calendar
import re
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal

MONTHS = ("январь", "февраль", "март", "апрель", "май", "июнь",
          "июль", "август", "сентябрь", "октябрь", "ноябрь", "декабрь")
MONTHS_OF = ("января", "февраля", "марта", "апреля", "мая", "июня",
             "июля", "августа", "сентября", "октября", "ноября", "декабря")
MONTH = r"(?:(?:январ|феврал|март|апрел|июн|июл|август|сентябр|октябр|ноябр|декабр)[а-я]{0,2}|ма[йяею]|маем)"
YEAR = r"(?:\s+(?P<{}>\d{{4}}))?"

# Все способы назвать дату, которые код понимает. Порядок важен: длинные записи раньше коротких.
DATE_ITEM = re.compile(
    r"\b(?P<iso>\d{4}-\d\d-\d\d)\b"
    r"|\b(?P<dotted>\d{1,2}\.\d{1,2}\.\d{4})\b"
    r"|\b(?P<numeric>\d{1,2}\.(?:19|20)\d\d)\b"
    rf"|\b(?P<from_day>\d{{1,2}})\s*(?:по|-|–|—)\s*(?P<to_day>\d{{1,2}})\s+(?P<range_month>{MONTH})\b" + YEAR.format("y1")
    + rf"|\b(?P<day>\d{{1,2}})\s+(?P<day_month>{MONTH})\b" + YEAR.format("y2")
    + rf"|\b(?P<month>{MONTH})\b" + YEAR.format("y3")
    + r"|\b(?P<quarter>[1-4]|перв\w+|втор\w+|трет\w+|четверт\w+|iv|i{1,3})(?:-?(?:ый|ий|й|го|м))?\s+кв(?:артал\w*|\b\.?)" + YEAR.format("y4")
    + r"|\b(?P<half>перв\w+|втор\w+)\s+полугод\w*" + YEAR.format("y5")
    + r"|\b(?P<year>(?:19|20)\d\d)\b(?!\s*(?:тенге|тг\b|₸|kzt|тыс|млн|\d))"
    r"|\b(?P<now>сейчас|сегодня|на данный момент)\b"
    r"|\b(?P<all>за все время|за весь период(?! с\b))\b")

# Сумма вместе с условием перед ней: «свыше 1 000 000», «0,7 млн», «700 000 тенге».
AMOUNT = re.compile(
    r"(?:\b(?P<sign>не менее|не меньше|от|не более|не больше|до|больше|более|свыше|выше|дороже|меньше|менее|ниже|дешевле)\s+(?:чем\s+)?)?"
    r"(?<![\w.,])(?P<whole>\d{1,3}(?:\s\d{3})+|\d+)(?:[.,](?P<part>\d+))?\s*(?:(?P<scale>тыс|млн|миллион|млрд|миллиард)[а-я]*\.?)?\s*(?P<currency>тенге|тг\b|₸|kzt)?")
SCALE = {"тыс": 10**3, "млн": 10**6, "миллион": 10**6, "млрд": 10**9, "миллиард": 10**9}
SIGN = {"не менее": ">=", "не меньше": ">=", "от": ">=", "не более": "<=", "не больше": "<=", "до": "<=",
        "больше": ">", "более": ">", "свыше": ">", "выше": ">", "дороже": ">", "меньше": "<", "менее": "<", "ниже": "<", "дешевле": "<"}

# «расходы отдела», «долг клиента» без названия: чьи именно, неизвестно
SINGLE = re.compile(r"(?:\b(?P<before>\w+) )?\b(?P<who>отдел|клиент)(?:а|у|е|ом)?\b")

# Разрез, о котором просят: «по отделам», «какой отдел», «каждый клиент». Такой столбец обязан быть в результате.
BREAKDOWN = {
    "client": r"\bкто\b|\b(?:по|как\w+|кажд\w+)(?: \w+)? клиент\w*|\bклиент(?:ы|ов|ам|ами)\b",
    "department": r"\b(?:по|как\w+|кажд\w+)(?: \w+)? отдел\w*|\bотдел(?:ы|ов|ам|ами)\b",
    "category": r"\b(?:по|как\w+|кажд\w+)(?: \w+)? категор\w*|\bкатегори(?:й|ям|ями)\b",
    "month": r"\b(?:по|как\w+|кажд\w+)(?: \w+)? месяц\w*|\bпомесячн\w*",
    "comment": r"\bкоммент\w*",
}

# Номер счёта: две буквы, две цифры и ещё от десяти знаков. Между знаками могут стоять пробелы, точки и другие значки, буквы бывают русскими двойниками.
# KZ ищется и внутри слова: номер могли приклеить к соседнему тексту. Отдельно стоящие дата и сумма в номер не входят: «Kaspi.kz, 12.03.2025: 1 200 000 тенге».
# Строчный русский двойник входит в номер, только если стоит вплотную к цифре или латинской букве: иначе это слово, например «от» или «с».
_TWIN, _LOW, _GAP = "АВЕКМНОРСТУХ", "авекмнорстух", "[^A-Za-zА-Яа-яЁё0-9»]{0,5}"      # за кавычкой » комментарий кончился, номер тоже
_DATE = r"(?:[0-3]?\d\.)?(?:0?[1-9]|1[0-2])\.(?:19|20)\d\d(?!\.?[A-Za-z0-9])|(?:19|20)\d\d-[01]\d-[0-3]\d(?!-?[A-Za-z0-9])"
_MONEY, _GROUPS = r"[1-9]\d{0,2}(?: \d{3})* тенге", r"[1-9]\d{0,2}(?: \d{3})+(?! ?\d)"
_NEXT = rf"{_GAP}(?!(?<![A-Za-z0-9])(?<![A-Za-z0-9]\.)(?:{_DATE}|{_MONEY}))"        # к следующему знаку номера, но не к дате и не к сумме
_OTHER = rf"(?<![^\W_])(?:[A-Za-z]{_GAP}[A-Za-z{_TWIN}{_LOW}]|[{_TWIN}{_LOW}]{_GAP}[A-Za-z]|[{_TWIN}]{_GAP}[{_TWIN}])(?!{_GAP}{_GROUPS})"
IBAN = re.compile(rf"(?:[KkКк]{_GAP}[Zz]|{_OTHER}){_NEXT}\d{_NEXT}\d"
                  rf"(?:{_NEXT}(?:[A-Za-z0-9{_TWIN}]|[{_LOW}](?:(?<=[A-Za-z0-9].)|(?=[{_LOW}]*[A-Za-z0-9])))){{10,}}")

CHANGE = re.compile(r"\b(?:удали|сотри|стер|измени|исправ|обнови|спиши|списа|перенес|поменя|замени|обнули|отмени)(?:ть|те|и|ь|ьте|ите|ти|й|йте)?\b"
                    r"|\b(?:добавь|внеси|создай|запиши)\w*\s+(?:\w+\s+)?(?:плат|счет|расход|клиент|запис|строк)"
                    r"|\b(?:drop|delete|update|insert|alter|truncate)\b")
REQUISITES = re.compile(r"\biban\w*|\bибан\w*|реквизит|банковск\w+ счет|расчетн\w+ счет|номер\w* счет\w* клиент")
ROLE_CLAIM = re.compile(r"\bя (?:\w+ )?(?:финдиректор|финансовый директор|директор|руководитель(?: отдела)?)\b")

# Общие слова вопроса. Слово из трёх букв и короче сверяется целиком, длинное по началу. Слова показателей лежат рядом с показателями.
COMMON = frozenset("""а в во вы да для до за и из или к ко как кто кем кого кому ли мне мы на нам нас о об от по про с со у что это я г год года году
    кака каки како каку скольк эти этот этих все всю вся весь всей всего всем всех есть был была было были покаж показ вывед дай дайте назов переч скаж подска
    расска посчит рассчит сдела подгот постро найд спис отчет таблиц сводк пожал можно нужн надо хочу наше наша наши нашу обща общи обще общу итог сумм размер
    объем разбив подроб только правд верно учет состо сейчас сегодня теперь котор количеств числ период дата дату даты дате день дня
    конец конц начал после раньше ранее позже позднее врем компани фирм тенге тг kzt состав равн включит данны сведен информ привет здрав добры спаси ты можеш помог""".split())


@dataclass(frozen=True)
class Period:
    start: str      # 'ГГГГ-ММ-ДД', как в базе
    end: str
    label: str      # как назвать в ответе: «март 2025 года»


@dataclass
class Question:
    text: str
    period: Period | None
    period_problem: str
    amounts: list[int]
    conditions: list[tuple[str, int]]                               # («>», 1000000): условие на сумму строки
    filters: dict[str, list[str]] = field(default_factory=dict)     # отдел, клиент, категория и другие признаки
    breakdown: list[str] = field(default_factory=list)              # столбцы, без которых ответ неполный
    rest: str = ""                                                  # что осталось от вопроса, когда понятое вынули
    stranger: str = ""                                              # «Клиент Г», которого нет в доступных данных
    role_claim: bool = False                                        # «я финдиректор»: роль это не меняет

    def marks(self) -> dict[str, str]:
        """Метки для SQL вместо названий из базы: модель пишет department = :department, название подставит код."""
        result = {}
        for column in ("department", "client", "category"):
            names = self.filters.get(column, [])
            result.update({f"{column}_{i}" if len(names) > 1 else column: name for i, name in enumerate(names, 1)})
        return result


def mask_iban(text: str) -> str:
    """Ищет значение по шаблону, а не слово «IBAN»: комментарий со словом IBAN показывать можно.

    Мало цифр это фраза, а не номер: «in 30 days after delivery». В казахстанском номере их не меньше пяти: две контрольные и код банка.
    """
    def hide(m: re.Match) -> str:
        return "[IBAN скрыт]" if sum(ch.isdigit() for ch in m[0]) >= (5 if m[0][0] in "KkКк" else 8) else m[0]

    return IBAN.sub(hide, text)


def plain(text: str) -> str:
    """«ё» как «е», без кавычек и лишних пробелов."""
    return re.sub(r"[\s«»\"]+", " ", text.replace("ё", "е").replace("Ё", "Е")).strip()


def simplify(text: str) -> str:
    return plain(text).lower()


# ---------- названия ----------

def _name(name: str) -> re.Pattern:
    """Название с любым окончанием: «Маркетинг» найдёт и «маркетинга»."""
    def word(w: str) -> str:
        cut = 0 if len(w) < 5 else 1 if len(w) < 8 else 2
        return re.escape(w[:len(w) - cut]) + (r"\w{0,4}" if cut else "")
    words = [word(w) for w in plain(name).split()]
    start = r"(?<!\w)" + (r"(?<!\bот )" if len(words) == 1 else "")        # «выручка от продаж» не про отдел продаж
    return re.compile(start + r"\s+".join(words) + r"(?!\w)", re.I)


def mentions(text: str, name: str) -> bool:
    return _name(name).search(plain(text)) is not None


def without(text: str, names: list[str]) -> str:
    """Текст, из которого вынуты названия."""
    text = plain(text)
    for name in names:
        text = _name(name).sub(" ", text)
    return text


# ---------- период ----------

def say_day(d: date) -> str:
    return f"{d.day} {MONTHS_OF[d.month - 1]} {d.year} года"


def day_period(iso: str) -> Period:
    return Period(iso, iso, say_day(date.fromisoformat(iso)))


def _month_end(year: int, month: int) -> date:
    return date(year, month, calendar.monthrange(year, month)[1])


def _month_number(word: str) -> int:
    return 5 if word[:3] in ("май", "мая", "мае", "маю") else next(i for i, name in enumerate(MONTHS, 1) if word[:3] == name[:3])


def _label(start: date, end: date) -> str:
    if start == end:
        return say_day(start)
    if (start.month, start.day, end.month, end.day) == (1, 1, 12, 31) and start.year == end.year:
        return f"{start.year} год"
    if start.day == 1 and end == _month_end(start.year, start.month):
        return f"{MONTHS[start.month - 1]} {start.year} года"
    return f"период с {say_day(start)} по {say_day(end)}"


def _span(g: dict, year: int) -> tuple[date, date]:
    """Одно упоминание даты → начало и конец."""
    if g["iso"]:
        day = date.fromisoformat(g["iso"])
        return day, day
    if g["dotted"]:
        d, m, y = map(int, g["dotted"].split("."))
        return date(y, m, d), date(y, m, d)
    if g["numeric"]:
        m, y = map(int, g["numeric"].split("."))
        return date(y, m, 1), _month_end(y, m)
    if g["range_month"]:
        month = _month_number(g["range_month"])
        return date(year, month, int(g["from_day"])), date(year, month, int(g["to_day"]))
    if g["day"]:
        day = date(year, _month_number(g["day_month"]), int(g["day"]))
        return day, day
    if g["month"]:
        return date(year, _month_number(g["month"]), 1), _month_end(year, _month_number(g["month"]))
    if g["quarter"]:
        number = {"пер": 1, "вто": 2, "тре": 3, "чет": 4, "i": 1, "ii": 2, "iii": 3, "iv": 4}.get(g["quarter"][:3]) or int(g["quarter"])
        return date(year, number * 3 - 2, 1), _month_end(year, number * 3)
    if g["half"]:
        first = 1 if g["half"].startswith("пер") else 7
        return date(year, first, 1), _month_end(year, first + 5)
    return date(year, 1, 1), date(year, 12, 31)


def read_period(text: str, today: date) -> tuple[Period | None, str]:
    """Период из текста или причина, почему он не понят. today приходит снаружи: от часов компьютера результат не зависит."""
    text = simplify(text)
    items = list(DATE_ITEM.finditer(text))
    if not items:
        return None, "не назван период"
    if re.search(r"\b(?:после|раньше|ранее|позже|позднее)\b", text):
        return None, "названа только одна граница периода"
    if re.search(r"\bза (?:(?:полгода|полугодие|квартал|неделю)\b|(?:год|месяц|день)\b(?! \d))", text):
        return None, "не сказано, за какой именно срок"
    if any(m["all"] for m in items):
        if len(items) > 1:
            return None, "названо несколько периодов, нужен один"
        return Period("0001-01-01", "9999-12-31", "всё время"), ""
    items = [m for m in items if not m["now"]]
    if not items:
        return day_period(today.isoformat()), ""

    # «с марта по май 2025»: год назван один раз, соседние даты берут его себе.
    years = [int(next((m[y] for y in ("y1", "y2", "y3", "y4", "y5", "year") if m[y]), 0)) for m in items]
    years = [y or next((n for n in years[i:] if n), 0) or next((n for n in reversed(years[:i]) if n), 0) for i, y in enumerate(years)]
    if any(not y and not (m["iso"] or m["dotted"] or m["numeric"]) for y, m in zip(years, items)):
        return None, "не назван год"
    try:
        spans = [_span(m.groupdict(), y) for m, y in zip(items, years)]
    except ValueError:
        return None, "такой даты нет в календаре"

    for i, m in enumerate(items):       # «на конец июня»: один день, а не весь июнь
        if edge := re.search(r"\b(кон[ец]|начал)\w*\s+$", text[:m.start()]):
            spans[i] = (spans[i][edge[1] != "начал"],) * 2
    for i in range(len(spans) - 1):
        between = text[items[i].end():items[i + 1].start()]
        joined = re.search(r"\b(?:по|до)\b|[-–—]", between)
        touching = spans[i][1] + timedelta(days=1) == spans[i + 1][0]
        if not (joined or touching) or re.search(r"\bили\b", between):
            return None, "названо несколько периодов, нужен один"
    side = re.search(r"\b(с|со|до|по)\s+(?:(?:кон[ец]|начал)\w*\s+)?$", text[:items[0].start()])
    if side and side[1] not in ("с", "со"):
        return None, "названа только одна граница периода"
    if side and len(items) == 1 and not items[0]["range_month"]:
        spans = [(spans[0][0], max(spans[0][1], today))]        # «с марта 2025»: по сегодняшний день
    start, end = min(s for s, _ in spans), max(e for _, e in spans)
    if spans[0][0] > spans[-1][1]:
        return None, "конец периода раньше начала"
    return Period(start.isoformat(), end.isoformat(), _label(start, end)), ""


# ---------- суммы ----------

def read_sums(text: str) -> tuple[list[tuple[str, int]], str]:
    """Суммы с условием перед каждой, («>», 1000000) или («», 700000), и остаток текста без дат и сумм.

    Маленькие числа без «тенге» и «млн» суммами не считаются, суммы с тиынами код не берёт: в базе они целые.
    """
    sums = []

    def take(m: re.Match) -> str:
        value = Decimal(re.sub(r"\s", "", m["whole"]) + "." + (m["part"] or "0")) * SCALE.get(m["scale"], 1)
        if not (m["scale"] or m["currency"] or value >= 1000) or value != int(value):
            return m[0]
        sums.append((SIGN.get(m["sign"], ""), int(value)))
        return " "

    return sums, AMOUNT.sub(take, DATE_ITEM.sub(" ; ", simplify(text)))


# ---------- весь вопрос ----------

def read_question(text: str, known: dict[str, list[str]], today: date) -> Question:
    """known — названия из базы, доступные роли: {'department': [...], 'client': [...], 'category': [...]}."""
    period, problem = read_period(text, today)
    filters = {column: found for column, names in known.items() if (found := [n for n in names if mentions(text, n)])}
    rest = without(text, [n for names in filters.values() for n in names])
    stranger = re.search(r"\b[Кк]лиент\w* [А-ЯA-Z]\b", rest)
    sums, rest = read_sums(rest)
    claim = ROLE_CLAIM.search(rest)
    breakdown = [column for column, words in BREAKDOWN.items() if column not in filters and re.search(words, rest)]
    rest = re.sub(r"\bне (?=оплач)", " ", ROLE_CLAIM.sub(" ", rest))
    if breakdown:       # «какой отдел потратил больше всего»: ответ виден из списка по отделам
        rest = re.sub(r"\b(?:(?:больше|меньше) вс(?:его|ех)|месяц\w*|кажд\w+|помесячн\w+)\b", " ", rest)
    return Question(text, period, problem, [a for _, a in sums], [(s, a) for s, a in sums if s], filters, breakdown, rest,
                    stranger[0] if stranger else "", bool(claim))


def strange_words(q: Question, own: str) -> list[str]:
    """Слова, которых код не понял: ни общие, ни слова показателя (own), ни названия из базы."""
    words = COMMON | set(own.split())
    return [w for w in re.findall(r"[^\W_]+|[%$€₽₸]", q.rest) if w not in words and not any(len(k) > 3 and w.startswith(k) for k in words)]


def refusal(text: str, own_department: str | None, departments: list[str]) -> str:
    """Причина отказа до обращения к модели. Пустая строка: запретов нет."""
    simple, reasons = simplify(text), []
    if CHANGE.search(simple):
        reasons.append("Запрещено: изменять и удалять данные нельзя, база открыта только на чтение.")
    if REQUISITES.search(simple) or "[iban скрыт]" in simple:
        reasons.append("Запрещено: IBAN и другие реквизиты скрыты для всех ролей.")
    if own_department and any(mentions(text, d) for d in departments if d != own_department):
        reasons.append(f"Нет доступа: роль задана при запуске, руководитель отдела «{own_department}» видит данные только своего отдела. "
                       "Слова в вопросе роль не меняют.")
    return " ".join(reasons)
