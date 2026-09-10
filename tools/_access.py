"""Доступы к Telegram для скриптов из tools/.

Берутся из окружения: TG_API_ID, TG_API_HASH, TG_SESSION. В проекте они не
хранятся. Если переменные ещё не подхвачены оболочкой, значения читаются из
блока env в ~/.claude/settings.json — там их единственный источник.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

KEYS = ("TG_API_ID", "TG_API_HASH", "TG_SESSION")
SETTINGS = Path.home() / ".claude" / "settings.json"


def credentials() -> tuple[int, str, str]:
    values = {key: os.environ.get(key, "").strip() for key in KEYS}

    if not all(values.values()) and SETTINGS.is_file():
        env = json.loads(SETTINGS.read_text(encoding="utf-8")).get("env", {})
        for key in KEYS:
            values[key] = values[key] or str(env.get(key, "")).strip()

    missing = [key for key in KEYS if not values[key]]
    if missing:
        raise SystemExit("нет доступов: " + ", ".join(missing))

    return int(values["TG_API_ID"]), values["TG_API_HASH"], values["TG_SESSION"]
