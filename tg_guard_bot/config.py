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


def _bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name, "").strip().lower()
    if not raw:
        return default
    return raw not in {"0", "false", "no", "off"}


def _int_set(name: str) -> frozenset[int]:
    raw = os.environ.get(name, "")
    return frozenset(int(part) for part in raw.replace(";", ",").split(",") if part.strip())


@dataclass(frozen=True)
class Config:
    token: str
    guarded_chats: frozenset[int]
    owner_ids: frozenset[int]
    admin_log_chat_id: int | None
    captcha_timeout: int
    max_attempts: int
    ban_after_failures: int
    strike_ttl_seconds: int
    mute_fallback_seconds: int
    unverified_tag: str
    hide_join_messages: bool
    hide_leave_messages: bool
    db_path: Path
    log_level: str

    def guards(self, chat_id: int) -> bool:
        """Жёсткий список из .env. Пусто — ограничения по чатам нет, решает реестр."""
        return not self.guarded_chats or chat_id in self.guarded_chats

    def owns(self, user_id: int) -> bool:
        return user_id in self.owner_ids


def load_config(env_file: str | os.PathLike[str] | None = ".env") -> Config:
    if env_file is not None:
        _load_dotenv(Path(env_file))

    token = os.environ.get("BOT_TOKEN", "").strip()
    if not token:
        raise RuntimeError("BOT_TOKEN не задан")

    admin_log = os.environ.get("ADMIN_LOG_CHAT_ID", "").strip()

    return Config(
        token=token,
        guarded_chats=_int_set("GUARDED_CHATS"),
        owner_ids=_int_set("OWNER_IDS"),
        admin_log_chat_id=int(admin_log) if admin_log else None,
        captcha_timeout=_int("CAPTCHA_TIMEOUT", 900),
        max_attempts=_int("MAX_ATTEMPTS", 3),
        ban_after_failures=_int("BAN_AFTER_FAILURES", 3),
        strike_ttl_seconds=_int("STRIKE_TTL_SECONDS", 7 * 24 * 3600),
        mute_fallback_seconds=_int("MUTE_FALLBACK_SECONDS", 3600),
        unverified_tag=os.environ.get("UNVERIFIED_TAG", "не проверен").strip()[:16],
        hide_join_messages=_bool("HIDE_JOIN_MESSAGES", True),
        hide_leave_messages=_bool("HIDE_LEAVE_MESSAGES", True),
        db_path=Path(os.environ.get("DB_PATH", "guard.sqlite3")),
        log_level=os.environ.get("LOG_LEVEL", "INFO").upper(),
    )
