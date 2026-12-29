"""Добавка: вход в модель через Claude CLI, где человек уже вошёл в свой аккаунт. Удалите файл, и вход исчезнет, остальное работает.

CLI запускается из пустой временной папки, без инструментов, настроек, памяти и CLAUDE.md: прочитать базу или эталоны ему нечем.
Сам CLI дописывает к запросу почту аккаунта и путь этой временной папки. Если это лишнее, берите вход через ключ API.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile

from assistant.llm import EFFORT, MODEL, SCHEMA, SYSTEM, ModelError, parse

LABEL = "Claude CLI"


def ask(user: str) -> dict:
    exe = shutil.which("claude")
    if not exe:
        raise ModelError("программа claude не установлена, войдите через ключ: --via api")
    env = {k: v for k, v in os.environ.items() if not k.startswith("CLAUDE") and k != "ANTHROPIC_BASE_URL"}
    command = [exe, "-p", "--model", MODEL, "--effort", EFFORT, "--tools", "", "--strict-mcp-config", "--setting-sources", "",
               "--no-session-persistence", "--disable-slash-commands", "--permission-prompts", "none", "--output-format", "json",
               "--system-prompt", SYSTEM, "--json-schema", json.dumps(SCHEMA)]
    with tempfile.TemporaryDirectory() as empty:
        try:
            done = subprocess.run(command, input=user, capture_output=True, text=True, encoding="utf-8", env=env, cwd=empty, timeout=180)
        except subprocess.TimeoutExpired as error:
            raise ModelError("claude не ответил за три минуты") from error
    reply = parse(done.stdout)
    if done.returncode or reply.get("is_error") or not isinstance(reply.get("structured_output"), dict):
        raise ModelError(f"claude закончил с ошибкой, код {done.returncode}")
    return reply["structured_output"]
