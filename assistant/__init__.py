"""Ассистент по финансовым данным. Ключ и настройки читаются из файла .env, в репозитории его нет."""
import os
from pathlib import Path

_env = Path(__file__).resolve().parent.parent / ".env"
if _env.exists():
    for _line in _env.read_text(encoding="utf-8").splitlines():
        _name, _sep, _value = _line.partition("=")
        if _sep and not _line.startswith("#") and _value.strip():
            os.environ.setdefault(_name.strip(), _value.strip())
