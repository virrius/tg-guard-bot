from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest
from aiogram.enums import ChatMemberStatus
from aiogram.types import ChatPermissions, User

from tg_guard_bot.config import Config
from tg_guard_bot.gate import Gate
from tg_guard_bot.registry import Registry
from tg_guard_bot.storage import Storage

CHAT_ID = -1001234567890
DEFAULT_PERMISSIONS = ChatPermissions(can_send_messages=True)


class FakeBot:
    id = 424242

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict]] = []
        self.members: dict[int, SimpleNamespace] = {}
        self.admin = SimpleNamespace(
            status=ChatMemberStatus.ADMINISTRATOR,
            can_restrict_members=True,
            can_delete_messages=True,
            can_manage_tags=True,
        )

    def _record(self, name: str, **kwargs: object) -> None:
        self.calls.append((name, kwargs))

    def names(self) -> list[str]:
        return [name for name, _ in self.calls]

    async def restrict_chat_member(self, **kwargs: object) -> bool:
        self._record("restrict_chat_member", **kwargs)
        return True

    async def ban_chat_member(self, **kwargs: object) -> bool:
        self._record("ban_chat_member", **kwargs)
        return True

    async def unban_chat_member(self, **kwargs: object) -> bool:
        self._record("unban_chat_member", **kwargs)
        return True

    async def set_chat_member_tag(self, **kwargs: object) -> bool:
        self._record("set_chat_member_tag", **kwargs)
        return True

    async def send_message(self, **kwargs: object) -> SimpleNamespace:
        self._record("send_message", **kwargs)
        return SimpleNamespace(message_id=100, ephemeral_message_id=200)

    async def delete_ephemeral_message(self, **kwargs: object) -> bool:
        self._record("delete_ephemeral_message", **kwargs)
        return True

    async def delete_message(self, **kwargs: object) -> bool:
        self._record("delete_message", **kwargs)
        return True

    async def edit_message_text(self, **kwargs: object) -> bool:
        self._record("edit_message_text", **kwargs)
        return True

    async def approve_chat_join_request(self, **kwargs: object) -> bool:
        self._record("approve_chat_join_request", **kwargs)
        return True

    async def decline_chat_join_request(self, **kwargs: object) -> bool:
        self._record("decline_chat_join_request", **kwargs)
        return True

    async def get_chat_member(self, **kwargs: object) -> SimpleNamespace:
        self._record("get_chat_member", **kwargs)
        return self.members.get(kwargs["user_id"], self.admin)  # type: ignore[index]

    async def leave_chat(self, **kwargs: object) -> bool:
        self._record("leave_chat", **kwargs)
        return True

    async def get_chat(self, chat_id: int) -> SimpleNamespace:
        self._record("get_chat", chat_id=chat_id)
        return SimpleNamespace(permissions=DEFAULT_PERMISSIONS)


def make_config(db_path: Path, **overrides: object) -> Config:
    values: dict[str, object] = {
        "token": "test",
        "admin_log_chat_id": None,
        "captcha_timeout": 300,
        "max_attempts": 1,
        "ban_after_failures": 3,
        "db_path": db_path,
        "log_level": "INFO",
    }
    values.update(overrides)
    return Config(**values)  # type: ignore[arg-type]


def make_registry(bot: FakeBot, storage: Storage) -> Registry:
    return Registry(bot, storage)  # type: ignore[arg-type]


@pytest.fixture
async def gate(tmp_path: Path) -> tuple[Gate, FakeBot, Storage]:
    db_path = tmp_path / "test.sqlite3"
    storage = Storage(db_path)
    await storage.open()
    bot = FakeBot()
    yield Gate(bot, make_config(db_path), storage), bot, storage
    await storage.close()


def user(user_id: int = 777) -> User:
    return User(id=user_id, is_bot=False, first_name="Тест")


@pytest.mark.asyncio
async def test_join_mutes_and_creates_pending(gate) -> None:
    guard, bot, storage = gate
    await guard.on_join(CHAT_ID, user())

    assert "restrict_chat_member" in bot.names()
    assert "send_message" in bot.names()
    pending = await storage.get(CHAT_ID, 777)
    assert pending is not None
    assert pending.ephemeral_message_id == 200


@pytest.mark.asyncio
async def test_correct_answer_restores_permissions(gate) -> None:
    guard, bot, storage = gate
    await guard.on_join(CHAT_ID, user())
    pending = await storage.get(CHAT_ID, 777)
    assert pending is not None

    closed, _ = await guard.on_answer(CHAT_ID, user(), pending.answer)

    assert closed is True
    assert await storage.get(CHAT_ID, 777) is None
    assert "delete_ephemeral_message" in bot.names()
    restore = [kwargs for name, kwargs in bot.calls if name == "restrict_chat_member"][-1]
    assert restore["permissions"] is DEFAULT_PERMISSIONS
    assert "until_date" not in restore


@pytest.mark.asyncio
async def test_single_wrong_answer_kicks(gate) -> None:
    guard, bot, storage = gate
    await guard.on_join(CHAT_ID, user())
    pending = await storage.get(CHAT_ID, 777)
    assert pending is not None
    wrong = (pending.answer + 1) % 5

    closed, _ = await guard.on_answer(CHAT_ID, user(), wrong)

    assert closed is True
    assert await storage.get(CHAT_ID, 777) is None
    assert bot.names().count("ban_chat_member") == 1
    assert bot.names().count("unban_chat_member") == 1


@pytest.mark.asyncio
async def test_third_failure_bans_permanently(gate) -> None:
    guard, bot, storage = gate

    async def fail_once() -> None:
        await guard.on_join(CHAT_ID, user())
        pending = await storage.get(CHAT_ID, 777)
        assert pending is not None
        await guard.on_answer(CHAT_ID, user(), (pending.answer + 1) % 5)

    await fail_once()
    await fail_once()
    assert await storage.strikes(CHAT_ID, 777) == 2
    assert bot.names().count("unban_chat_member") == 2

    await fail_once()

    assert bot.names().count("ban_chat_member") == 3
    assert bot.names().count("unban_chat_member") == 2
    assert await storage.strikes(CHAT_ID, 777) == 0


@pytest.mark.asyncio
async def test_success_resets_strikes(gate) -> None:
    guard, _, storage = gate
    await guard.on_join(CHAT_ID, user())
    pending = await storage.get(CHAT_ID, 777)
    assert pending is not None
    await guard.on_answer(CHAT_ID, user(), (pending.answer + 1) % 5)
    assert await storage.strikes(CHAT_ID, 777) == 1

    await guard.on_join(CHAT_ID, user())
    pending = await storage.get(CHAT_ID, 777)
    assert pending is not None
    await guard.on_answer(CHAT_ID, user(), pending.answer)

    assert await storage.strikes(CHAT_ID, 777) == 0


@pytest.mark.asyncio
async def test_stale_strikes_expire(tmp_path: Path) -> None:
    db_path = tmp_path / "ttl.sqlite3"
    storage = Storage(db_path)
    await storage.open()

    assert await storage.add_strike(CHAT_ID, 777, ttl=3600) == 1
    assert await storage.add_strike(CHAT_ID, 777, ttl=3600) == 2
    assert await storage.add_strike(CHAT_ID, 777, ttl=-1) == 1

    await storage.close()


@pytest.mark.asyncio
async def test_extra_attempts_are_configurable(tmp_path: Path) -> None:
    db_path = tmp_path / "attempts.sqlite3"
    storage = Storage(db_path)
    await storage.open()
    bot = FakeBot()
    guard = Gate(bot, make_config(db_path, max_attempts=2), storage)

    await guard.on_join(CHAT_ID, user())
    pending = await storage.get(CHAT_ID, 777)
    assert pending is not None
    wrong = (pending.answer + 1) % 5

    closed, _ = await guard.on_answer(CHAT_ID, user(), wrong)
    assert closed is False
    assert (await storage.get(CHAT_ID, 777)).attempts == 1

    closed, _ = await guard.on_answer(CHAT_ID, user(), wrong)
    assert closed is True
    assert "ban_chat_member" in bot.names()
    await storage.close()


@pytest.mark.asyncio
async def test_leaving_during_captcha_lifts_the_mute(gate) -> None:
    guard, bot, storage = gate
    await guard.on_join(CHAT_ID, user())

    await guard.on_leave(CHAT_ID, 777)

    assert await storage.get(CHAT_ID, 777) is None
    restore = [kwargs for name, kwargs in bot.calls if name == "restrict_chat_member"][-1]
    assert restore["permissions"] is DEFAULT_PERMISSIONS


@pytest.mark.asyncio
async def test_sweep_kicks_expired(tmp_path: Path) -> None:
    storage = Storage(tmp_path / "sweep.sqlite3")
    await storage.open()
    bot = FakeBot()
    guard = Gate(bot, make_config(tmp_path / "sweep.sqlite3", captcha_timeout=-1), storage)

    await guard.on_join(CHAT_ID, user())
    await guard.sweep()

    assert await storage.get(CHAT_ID, 777) is None
    assert "ban_chat_member" in bot.names()
    await storage.close()
