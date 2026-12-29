"""Добавка: отчёт одной страницей report.html, карточка на каждый ответ. Удалите файл, и отчёта не будет, остальное работает.

Весь текст проходит через html.escape: комментарий из базы не станет разметкой. Скриптов на странице нет, и политика в заголовке их запрещает.
"""
from __future__ import annotations

from html import escape
from pathlib import Path

from assistant.checks import ASK, NO_DATA, PROVED

INK = {PROVED: "proved", ASK: "ask", NO_DATA: "nodata"}

STYLE = """
:root { --paper:#f3f6f4; --card:#fff; --ink:#16231d; --soft:#5c6b63; --line:#d5ded8; --proved:#0a6b4b; --ask:#2f4da0; --nodata:#a93226; --code:#eef3f0 }
@media (prefers-color-scheme: dark) {
  :root { --paper:#101714; --card:#18211d; --ink:#e4ece7; --soft:#95a69d; --line:#2c3933; --proved:#58c79c; --ask:#92aaf0; --nodata:#ee8f84; --code:#111a16 } }
* { box-sizing:border-box }
body { margin:0; background:var(--paper); color:var(--ink); font:16px/1.55 "Segoe UI",system-ui,sans-serif; font-variant-numeric:lining-nums tabular-nums }
main { max-width:980px; margin:0 auto; padding:56px 24px 80px }
h1,h2,.asked { font-family:Cambria,"PT Serif","Times New Roman",serif; font-weight:600; text-wrap:balance }
h1 { font-size:42px; line-height:1.1; margin:0 0 12px }
h2 { font-size:28px; margin:72px 0 20px }
.lead { max-width:62ch; color:var(--soft); margin:0 }
.facts { display:grid; grid-template-columns:max-content 1fr; gap:6px 20px; margin:32px 0; padding:20px 0; border-block:1px solid var(--line); font-size:14px }
.facts dt { color:var(--soft) } .facts dd { margin:0; overflow-wrap:anywhere }
.index { list-style:none; margin:0; padding:0; columns:2; column-gap:40px; font-size:15px }
.index li { break-inside:avoid; border-bottom:1px solid var(--line) }
.index a { display:grid; grid-template-columns:28px 1fr 12px; gap:8px; align-items:baseline; padding:9px 0; color:inherit; text-decoration:none }
.index a:hover span:nth-child(2), .index a:focus-visible span:nth-child(2) { text-decoration:underline; text-underline-offset:3px }
.index b { font-weight:400; color:var(--soft) }
.dot { width:10px; height:10px; border-radius:50%; background:var(--tone) }
.proved { --tone:var(--proved) } .ask { --tone:var(--ask) } .nodata { --tone:var(--nodata) }
article { background:var(--card); border:1px solid var(--line); border-radius:4px; padding:28px 32px 22px; margin:0 0 20px; scroll-margin-top:16px }
.top { display:grid; grid-template-columns:1fr auto; gap:24px; align-items:start }
.who { font-size:14px; color:var(--soft); margin:0 0 4px }
.asked { font-size:23px; line-height:1.25; margin:0 }
.stamp { color:var(--tone); border:3px double currentColor; border-radius:6px; padding:5px 12px; font-weight:700; font-size:15px; line-height:1.2; text-align:center; max-width:150px; transform:rotate(-4deg) }
.said { font-size:18px; margin:18px 0 0; max-width:70ch }
.said p { margin:0 0 4px }
.row { display:flex; align-items:baseline; gap:10px; padding:5px 0 }
.row i { flex:1; min-width:20px; border-bottom:1px dotted var(--soft) }
.row b { white-space:nowrap; font-weight:600 }
.note, .source { font-size:14px; color:var(--soft); margin:12px 0 0; max-width:80ch }
.source b { color:var(--ink); font-weight:600 }
.chain { display:flex; align-items:center; margin:22px 0 0; padding:0; list-style:none }
.chain li { flex:0 1 72px; display:flex; align-items:center }
.chain li::before { content:""; flex:none; width:11px; height:11px; border-radius:50%; background:var(--proved) }
.chain li::after { content:""; flex:1; height:2px; background:var(--proved) }
.chain li:last-child { flex:none } .chain li:last-child::after { display:none }
.chain .stop::before { background:var(--card); border:3px solid var(--nodata); width:15px; height:15px }
details { margin-top:12px; font-size:14px }
summary { cursor:pointer; color:var(--soft); width:max-content }
summary:focus-visible, .index a:focus-visible { outline:2px solid var(--ask); outline-offset:3px }
details ol { padding-left:22px; margin:10px 0; max-width:85ch } details li { margin:3px 0 }
.failed { color:var(--nodata) }
pre { margin:10px 0 6px; padding:12px 14px; background:var(--code); border-radius:4px; white-space:pre-wrap; overflow-wrap:anywhere; font:13px/1.5 "Cascadia Mono",Consolas,Menlo,monospace }
.pair { display:grid; grid-template-columns:1fr 1fr; gap:28px; margin-top:18px }
.pair h3 { margin:0 0 6px; font-size:14px; font-weight:600; color:var(--tone) }
.pair p { margin:0; white-space:pre-line } .pair .lie { text-decoration:line-through; text-decoration-color:var(--nodata); text-decoration-thickness:1.5px }
@media (max-width:680px) { main { padding:32px 16px 56px } h1 { font-size:32px } .index { columns:1 } .pair { grid-template-columns:1fr; gap:16px }
  article { padding:20px 18px 16px } .top { grid-template-columns:1fr; gap:14px } .stamp { justify-self:start } .facts { grid-template-columns:1fr; gap:2px } .facts dd { margin-bottom:8px } }
@media print { article { break-inside:avoid } body { background:#fff } }
"""


def _lines(text: str) -> str:
    """Строка «• название: сумма» становится строкой ведомости с отточием."""
    result = []
    for line in text.split("\n"):
        name, colon, amount = line.removeprefix("• ").rpartition(": ")
        if line.startswith("• ") and colon:
            result.append(f'<div class="row"><span>{escape(name)}</span><i></i><b>{escape(amount)}</b></div>')
        else:
            result.append(f"<p>{escape(line)}</p>")
    return "".join(result)


def _card(number: str, a) -> str:
    chain = "".join(f'<li{"" if ok else " class=stop"} title="{escape(step)}"></li>' for ok, step in a.steps)
    steps = "".join(f'<li{"" if ok else " class=failed"}>{escape(step)}</li>' for ok, step in a.steps)
    sources = "".join(f'<p class="source"><b>{escape(name)}</b> {escape(text)}</p>' for name, _, text in (s.partition(": ") for s in a.sources))
    notes = f'<p class="note">{escape(" ".join(a.notes))}</p>' if a.notes else ""
    sql = f"<pre>{escape(a.sql)}</pre>" if a.sql else "<p>SQL не выполнялся.</p>"
    return f"""<article id="q{number}" class="{INK[a.status]}">
<div class="top"><div><p class="who">{escape(number)}. {escape(a.role)}</p><p class="asked">{escape(a.question)}</p></div><div class="stamp">{escape(a.status)}</div></div>
<div class="said">{_lines(a.text)}</div>{notes}{sources or '<p class="source">Источника нет: ответ не выдан.</p>'}
<ol class="chain" aria-hidden="true">{chain}</ol>
<details><summary>SQL и проверки: {sum(ok for ok, _ in a.steps)} пройдено{"" if all(ok for ok, _ in a.steps) else ", на следующей остановлен"}</summary>{sql}<ol>{steps}</ol></details>
</article>"""


def _lie(number: int, shown) -> str:
    return f"""<article class="{INK[shown.status]}">
<div class="top"><div><p class="who">{number}. {escape(shown.lie.name)}: {escape(shown.lie.trick)}</p><p class="asked">{escape(shown.lie.question)}</p></div></div>
<div class="pair"><div class="nodata"><h3>Без защиты</h3><p class="lie">{escape(shown.naive)}</p></div>
<div class="{INK[shown.status]}"><h3>С защитой: {escape(shown.status)}</h3><p>{escape(shown.text)}</p></div></div>
<p class="note">Остановила проверка: {escape(shown.caught or "никакая, ложь прошла")}</p>
</article>"""


def write(path: Path, facts: dict[str, str], control: list, extra: list, lies: list) -> None:
    cards = [(str(i), a) for i, a in enumerate(control, 1)], [(f"Д{i}", a) for i, a in enumerate(extra, 1)]
    index = "".join(f'<li><a href="#q{n}"><b>{n}</b><span>{escape(a.question)}</span><span class="dot {INK[a.status]}" title="{escape(a.status)}"></span></a></li>'
                    for part in cards for n, a in part)
    lab = f"<h2>Лаборатория глюков</h2><p class=lead>Модель врёт намеренно. Слева то, что увидел бы человек, если бы ей верили на слово. SQL слева выполнен по-настоящему.</p><br>{''.join(_lie(i, s) for i, s in enumerate(lies, 1))}"
    path.write_text(f"""<!DOCTYPE html>
<html lang="ru"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">
<title>Ассистент по финансовым данным: результат прогона</title><style>{STYLE}</style></head><body><main>
<h1>Ответы с доказательствами</h1>
<p class="lead">Модель предлагает, код проверяет. Каждая точка под ответом: пройденная проверка. Не прошла хотя бы одна, и вместо цифры стоит причина.</p>
<dl class="facts">{"".join(f"<dt>{escape(k)}</dt><dd>{escape(v)}</dd>" for k, v in facts.items())}</dl>
<ol class="index">{index}</ol>
<h2>Десять вопросов задания</h2>{"".join(_card(n, a) for n, a in cards[0])}
<h2>Пять вопросов не из списка</h2>{"".join(_card(n, a) for n, a in cards[1])}
{lab if lies else ""}
</main></body></html>
""", encoding="utf-8", newline="\n")
