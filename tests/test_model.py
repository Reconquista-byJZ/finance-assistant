"""Сбой модели: отказ, обрыв, кривой ответ. Программа не падает, человек видит статус и причину."""
import json

import anthropic
import httpx2  # на нём работает SDK, ставится вместе с ним
import pytest
from conftest import TODAY, reply

from assistant import db, llm, pipeline

QUESTION = "Какая выручка за март 2025?"


@pytest.mark.parametrize("broken", [{}, {"metric": "revenue"}, reply() | {"phrase": None}, reply() | {"clauses": "glossary#1"}, reply() | {"extra": 1}])
def test_malformed_reply_is_refused(broken):
    a = pipeline.answer("Какая выручка за март 2025?", db.make_role("cfo"), lambda user: broken, TODAY)
    assert a.status == "Недостаточно данных" and "не по форме" in a.text


def through_api(monkeypatch, handler):
    """Настоящий SDK, подменена только сеть: видно, что ушло бы на сервер и как разобран ответ."""
    real, network = anthropic.Anthropic, httpx2.Client(transport=httpx2.MockTransport(handler))
    monkeypatch.setattr(anthropic, "Anthropic", lambda **kwargs: real(api_key="test", max_retries=0, http_client=network, **kwargs))
    return pipeline.answer(QUESTION, db.make_role("cfo"), llm.ask_api, TODAY)


def server(text=json.dumps(reply()), reason="end_turn", status=200, seen=None):
    def handler(request):
        if seen is not None:
            seen.update(json.loads(request.content), headers=dict(request.headers))
        if status != 200:
            return httpx2.Response(status, json={"type": "error", "error": {"type": "error", "message": "x"}})
        return httpx2.Response(200, json={
            "id": "msg_1", "type": "message", "role": "assistant", "model": llm.MODEL, "stop_reason": reason, "stop_sequence": None,
            "content": [{"type": "thinking", "thinking": "", "signature": "x"}, {"type": "text", "text": text}], "usage": {"input_tokens": 1, "output_tokens": 1}})
    return handler


def test_api_request_and_answer(monkeypatch):
    seen = {}
    assert through_api(monkeypatch, server(seen=seen)).status == "Проверено"
    assert seen["model"] == llm.MODEL and seen["output_config"]["effort"] == "low" and seen["output_config"]["format"]["schema"] == llm.SCHEMA
    assert seen["fallbacks"] == "default" and "server-side-fallback" in seen["headers"]["anthropic-beta"]
    assert "tools" not in seen and "KZ00" not in str(seen)      # у модели нет ни инструментов, ни реквизитов


@pytest.mark.parametrize("reason", ["refusal", "max_tokens", "schema_enforcement_failed"])
def test_api_unfinished_answer_has_a_reason(monkeypatch, reason):
    a = through_api(monkeypatch, server(reason=reason))
    assert a.status == "Недостаточно данных" and reason in a.text


@pytest.mark.parametrize("status", [401, 429, 500])
def test_api_error_has_a_reason(monkeypatch, status):
    a = through_api(monkeypatch, server(status=status))
    assert a.status == "Недостаточно данных" and str(status) in a.text and "тенге" not in a.text


@pytest.mark.parametrize("error", [httpx2.ConnectError("x"), httpx2.ReadTimeout("x")])
def test_lost_connection_has_a_reason(monkeypatch, error):
    def handler(request):
        raise error
    a = through_api(monkeypatch, handler)
    assert a.status == "Недостаточно данных" and "нет связи" in a.text


@pytest.mark.parametrize("text", ["{кривой json", "", "[1]", "null"])
def test_api_bad_json_has_a_reason(monkeypatch, text):
    a = through_api(monkeypatch, server(text))
    assert a.status == "Недостаточно данных" and "не разобрать" in a.text


def test_unknown_failure_closes_the_answer():
    a = pipeline.answer(QUESTION, db.make_role("cfo"), lambda user: 1 / 0, TODAY)
    assert a.status == "Недостаточно данных" and "ZeroDivisionError" in a.text
