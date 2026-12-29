"""Запуск ассистента. Команды: init, ask, check и по одной на каждую добавку из папки extras."""
from __future__ import annotations

import argparse
import importlib
import os
import sys
from datetime import date
from pathlib import Path

from assistant import db, llm, report
from assistant.pipeline import answer

ROOT = Path(__file__).resolve().parent


def extra(name: str):
    """Добавка лежит отдельным файлом. Нет файла: нет и её команды, остальное работает."""
    return importlib.import_module(f"extras.{name}") if (ROOT / "extras" / f"{name}.py").exists() else None


def way(name: str) -> tuple:
    """Вход в модель: функция вызова, как его назвать и какой день считать сегодняшним."""
    if name == "api":
        return llm.ask_api, "ключ API", date.today()
    module = extra(name)
    if name == "tape":
        return module.ask, module.label(), module.today() or date.today()
    return module.ask, module.LABEL, date.today()


def check(args) -> None:
    ask, label, today = way(args.via)
    log = {}

    def ask_and_log(user: str) -> dict:
        log[user] = ask(user)
        return log[user]

    before = report.checksum()
    control = report.run(report.questions("control"), ask_and_log, today)
    others = report.run(report.questions("extra"), ask_and_log, today)
    facts = report.facts(label, today, before, report.checksum())
    Path(args.out).write_text(report.to_markdown(facts, control, others), encoding="utf-8", newline="\n")
    if page := extra("page"):
        lab = extra("lab")
        page.write(Path(args.out).with_name("report.html"), facts, control, others, lab.run_all(today) if lab else [])
    for number, a in enumerate(control + others, 1):
        print(f"{number:>2}. {a.status:<20} {a.question}")
    print(f"\nВход в модель: {label}\nПодробно: {args.out}")
    if args.record:     # вопросы с дополнительными эталонами нужны только тестам, поэтому в results.md их нет
        report.run(report.questions("etalons"), ask_and_log, today)
        extra("tape").save(log, today, label)


def ask(args) -> None:
    ask_model, label, today = way(args.via)
    role = db.make_role(args.role, args.dept)

    def reply(text: str) -> str:
        return report.to_text(answer(text, role, ask_model, today), args.checks)

    print(f"Роль: {role.title}. Вход в модель: {label}.")
    if args.question:
        return print("\n" + reply(args.question))
    print("Спрашивайте, например: «Какая выручка за март 2025?». Пустая строка закрывает диалог.")
    while text := input("\nВопрос: ").strip():      # каждый вопрос отдельный, памяти между ними нет
        print("Считаю…", end="\r", flush=True)
        print(f"{'':8}\r{reply(text)}")


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    ways = ["api", *(name for name in ("cli", "tape") if extra(name))]
    default = os.environ.get("ASSISTANT_VIA") or ("tape" if "tape" in ways and not os.environ.get("ANTHROPIC_API_KEY") else "api")
    parser = argparse.ArgumentParser(description="Ассистент по финансовым данным")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("init", help="создать базу из скрипта задания")
    one = commands.add_parser("ask", help="задать вопрос; без текста вопроса откроется диалог")
    one.add_argument("question", nargs="?")
    one.add_argument("--role", required=True, choices=db.ROLES)
    one.add_argument("--dept", help="отдел для роли head, как он записан в базе")
    one.add_argument("--checks", action="store_true", help="показать, какие проверки прошёл ответ")
    every = commands.add_parser("check", help="десять вопросов задания и пять своих, результат в results.md")
    every.add_argument("--out", default="results.md")
    every.add_argument("--record", action="store_true", help="записать ответы модели для повтора без ключа")
    for command in (one, every):
        command.add_argument("--via", choices=ways, default=default, help=f"вход в модель, сейчас {default}")
    if lab := extra("lab"):
        lab.add_command(commands)
    args = parser.parse_args()
    try:
        if args.command == "init":
            db.build_db()
            print(f"База создана: {db.DB_FILE}")
        else:
            {"ask": ask, "check": check}.get(args.command, getattr(args, "run", None))(args)
    except (ValueError, FileNotFoundError) as error:
        sys.exit(f"Ошибка запуска: {error}")
    except (EOFError, KeyboardInterrupt):       # Ctrl+C закрывает диалог без ошибки
        print()


if __name__ == "__main__":
    main()
