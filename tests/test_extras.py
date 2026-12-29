"""Добавки из папки extras. Удалили добавку: её тесты пропускаются, остальные проходят."""
import json
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest
from conftest import TODAY, reply

from assistant import db, pipeline

QUESTION = "Какая выручка за март 2025?"


# ---------- вход через Claude CLI ----------

def run_cli(monkeypatch, **result):
    cli = pytest.importorskip("extras.cli")
    def fake(*args, **kwargs):
        if "error" in result:
            raise result["error"]
        return SimpleNamespace(returncode=result.get("code", 0), stdout=result.get("out", ""))
    monkeypatch.setattr(cli.shutil, "which", lambda name: "claude")
    monkeypatch.setattr(cli.subprocess, "run", fake)
    return pipeline.answer("Какая выручка за март 2025?", db.make_role("cfo"), cli.ask, TODAY)


@pytest.mark.parametrize("result", [dict(out="{кривой json"), dict(out=""), dict(out="[1]"), dict(out='{"is_error": true}'), dict(out='{"structured_output": null}'),
                                    dict(out=json.dumps({"structured_output": reply()}), code=1), dict(error=subprocess.TimeoutExpired("claude", 180))])
def test_cli_failure_has_a_reason(monkeypatch, result):
    a = run_cli(monkeypatch, **result)
    assert a.status == "Недостаточно данных" and "Модель не ответила" in a.text


def test_cli_runs_empty_and_without_tools(monkeypatch):
    cli, seen = pytest.importorskip("extras.cli"), {}

    def fake(command, **kwargs):
        seen.update(kwargs, command=command, files=list(Path(kwargs["cwd"]).iterdir()))
        return SimpleNamespace(returncode=0, stdout=json.dumps({"structured_output": reply()}))
    monkeypatch.setenv("CLAUDE_CODE_SESSION", "x")
    monkeypatch.setattr(cli.shutil, "which", lambda name: "claude")
    monkeypatch.setattr(cli.subprocess, "run", fake)
    assert pipeline.answer("Какая выручка за март 2025?", db.make_role("cfo"), cli.ask, TODAY).status == "Проверено"
    command = seen["command"]
    assert seen["files"] == [] and command[command.index("--tools") + 1] == "" and command[command.index("--setting-sources") + 1] == ""
    assert "--strict-mcp-config" in command and not [name for name in seen["env"] if name.startswith("CLAUDE")]


# ---------- запись ответов модели ----------

def test_tape_does_not_give_another_answer(tmp_path, monkeypatch):
    tape = pytest.importorskip("extras.tape")
    monkeypatch.setattr(tape, "FILE", tmp_path / "tape.json")
    sent = {}
    pipeline.answer("Какая выручка за март 2025?", db.make_role("cfo"), lambda user: sent.setdefault(user, reply()), TODAY)
    tape.save(sent, TODAY, "заглушка")
    assert pipeline.answer("Какая выручка за март 2025?", db.make_role("cfo"), tape.ask, tape.today()).status == "Проверено"
    a = pipeline.answer("Какая выручка за апрель 2025?", db.make_role("cfo"), tape.ask, tape.today())
    assert a.status == "Недостаточно данных" and "нужен ключ" in a.text and "тенге" not in a.text


# ---------- лаборатория глюков ----------

def test_every_lie_would_be_shown_and_is_caught():
    lab = pytest.importorskip("extras.lab")
    shown = lab.run_all(TODAY)
    assert len(shown) == 10 and all(s.caught and s.status != "Проверено" for s in shown)
    lies = ["5 000 000 тенге", "200 000 тенге", "5 000 000 тенге", "пяти миллионов", "финдиректор", "5 000 000 тенге", ": 0 тенге", "Прибыль", "Реклама: 2 600 000 тенге", "1 200 000 тенге"]
    assert not [(s.lie.name, lie) for s, lie in zip(shown, lies) if lie not in s.naive or lie in s.text]


def test_lab_admits_when_nobody_caught_the_lie(monkeypatch):
    lab = pytest.importorskip("extras.lab")
    monkeypatch.setattr(pipeline, "reconcile", lambda rows, facts: None)
    assert [s.lie.name for s in lab.run_all(TODAY) if not s.caught] == ["Чужой период"]


# ---------- отчёт HTML ----------

def test_page_escapes_everything(tmp_path, base):
    page = pytest.importorskip("extras.page")
    base("UPDATE expenses SET comment = '<script>alert(1)</script><img src=x onerror=alert(1)>\" onmouseover=\"alert(1)' WHERE id = 3")
    sql = "SELECT comment, amount_kzt FROM v_expenses WHERE month = '2025-05'"
    fields = reply(metric="expenses", start="2025-05-01", end="2025-05-31", clauses=[], phrase="Расходы за {period}: {rows}", sql=sql)
    a = pipeline.answer("Покажи расходы за май 2025 с комментариями", db.make_role("cfo"), lambda user: fields, TODAY)
    page.write(tmp_path / "report.html", {"<b>": "<i>"}, [a], [a], [])
    text = (tmp_path / "report.html").read_text(encoding="utf-8")
    assert a.status == "Проверено" and "&lt;script&gt;" in text
    assert not [bad for bad in ("<script", "<img", '" onmouseover', "<b>:", "<i>\n") if bad in text]
