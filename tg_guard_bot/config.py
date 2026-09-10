from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


def _load_dotenv(path: Path) -> None:
    if not path.is_file():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        os.environ.setdefault(key.strip(), value.strip())


def _int(name: str, default: int) -> int:
    raw = os.environ.get(name, "").strip()
    return int(raw) if raw else default


@dataclass(frozen=True)
class Config:
    token: str
    admin_log_chat_id: int | None
    captcha_timeout: int
    max_attempts: int
    ban_after_failures: int
    db_path: Path
    log_level: str


def load_config(env_file: str | os.PathLike[str] | None = ".env") -> Config:
    if env_file is not None:
        _load_dotenv(Path(env_file))

    token = os.environ.get("BOT_TOKEN", "").strip()
    if not token:
        raise RuntimeError("BOT_TOKEN не задан")

    admin_log = os.environ.get("ADMIN_LOG_CHAT_ID", "").strip()

    return Config(
        token=token,
        admin_log_chat_id=int(admin_log) if admin_log else None,
        captcha_timeout=_int("CAPTCHA_TIMEOUT", 900),
        max_attempts=_int("MAX_ATTEMPTS", 1),
        ban_after_failures=_int("BAN_AFTER_FAILURES", 3),
        db_path=Path(os.environ.get("DB_PATH", "guard.sqlite3")),
        log_level=os.environ.get("LOG_LEVEL", "INFO").upper(),
    )
