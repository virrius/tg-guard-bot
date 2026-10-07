from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
from aiogram.enums import ChatMemberStatus, ChatType
from aiogram.exceptions import TelegramForbiddenError

from tg_guard_bot.gate import Gate
from tg_guard_bot.handlers.membership import on_join
from tg_guard_bot.storage import Storage
from tests.test_gate import CHAT_ID, FakeBot, make_config, make_registry, user


@pytest.fixture
async def env(tmp_path: Path):
    db_path = tmp_path / "requests.sqlite3"
    storage = Storage(db_path)
    await storage.open()
    bot = FakeBot()
    yield Gate(bot, make_config(db_path), storage), bot, storage
    await storage.close()


async def request(guard: Gate, storage: Storage, user_id: int = 777):
    await guard.on_request(CHAT_ID, "Комментарии", user(user_id), user_id)
    return await storage.get(CHAT_ID, user_id)


def private_deletes(bot: FakeBot) -> list[int]:
    return [
        kwargs["message_id"]
        for name, kwargs in bot.calls
        if name == "delete_message" and kwargs["chat_id"] == 777
    ]


@pytest.mark.asyncio
async def test_request_sends_captcha_to_private_chat(env) -> None:
    guard, bot, storage = env
    pending = await request(guard, storage)

    assert pending is not None and pending.via_request
    assert pending.plain_message_id == 100
    sent = [kwargs for name, kwargs in bot.calls if name == "send_message"]
    assert sent[0]["chat_id"] == 777
    assert "receiver_user_id" not in sent[0]
    assert "restrict_chat_member" not in bot.names()


@pytest.mark.asyncio
async def test_correct_answer_approves_request(env) -> None:
    guard, bot, storage = env
    pending = await request(guard, storage)

    closed, _ = await guard.on_answer(CHAT_ID, user(), pending.answer)

    assert closed is True
    assert await storage.get(CHAT_ID, 777) is None
    assert "approve_chat_join_request" in bot.names()
    assert "restrict_chat_member" not in bot.names()
    assert private_deletes(bot) == [100]


@pytest.mark.asyncio
async def test_wrong_answer_declines_without_kick(env) -> None:
    guard, bot, storage = env
    pending = await request(guard, storage)

    closed, _ = await guard.on_answer(CHAT_ID, user(), (pending.answer + 1) % 5)

    assert closed is True
    assert "decline_chat_join_request" in bot.names()
    assert "ban_chat_member" not in bot.names()
    assert await storage.strikes(CHAT_ID, 777) == 1
    assert private_deletes(bot) == [100]


@pytest.mark.asyncio
async def test_third_failed_request_bans(env) -> None:
    guard, bot, storage = env
    for _ in range(3):
        pending = await request(guard, storage)
        await guard.on_answer(CHAT_ID, user(), (pending.answer + 1) % 5)

    assert bot.names().count("decline_chat_join_request") == 3
    assert bot.names().count("ban_chat_member") == 1
    assert private_deletes(bot) == [100, 100, 100]


@pytest.mark.asyncio
async def test_silent_request_is_declined_on_timeout(tmp_path: Path) -> None:
    storage = Storage(tmp_path / "timeout.sqlite3")
    await storage.open()
    bot = FakeBot()
    guard = Gate(bot, make_config(tmp_path / "timeout.sqlite3", captcha_timeout=-1), storage)

    await request(guard, storage)
    await guard.sweep()

    assert await storage.get(CHAT_ID, 777) is None
    assert "decline_chat_join_request" in bot.names()
    assert private_deletes(bot) == [100]
    await storage.close()


@pytest.mark.asyncio
async def test_request_expired_during_downtime_is_declined_without_strike(tmp_path: Path) -> None:
    storage = Storage(tmp_path / "downtime.sqlite3")
    await storage.open()
    bot = FakeBot()
    guard = Gate(bot, make_config(tmp_path / "downtime.sqlite3", captcha_timeout=-1), storage)

    await request(guard, storage)
    assert await guard.forget_expired() == 1

    assert "decline_chat_join_request" in bot.names()
    assert await storage.strikes(CHAT_ID, 777) == 0
    await storage.close()


@pytest.mark.asyncio
async def test_unreachable_requester_is_declined_without_strike(env) -> None:
    guard, bot, storage = env

    async def refuse(**kwargs: object) -> None:
        raise TelegramForbiddenError(method=None, message="bot can't initiate conversation")

    bot.send_message = refuse  # type: ignore[method-assign]
    pending = await request(guard, storage)

    assert pending is None
    assert "decline_chat_join_request" in bot.names()
    assert await storage.strikes(CHAT_ID, 777) == 0


@pytest.mark.asyncio
async def test_join_after_approved_request_is_not_gated(env) -> None:
    guard, bot, storage = env
    registry = make_registry(bot, storage)
    event = SimpleNamespace(
        chat=SimpleNamespace(id=CHAT_ID, type=ChatType.SUPERGROUP, title="Комментарии"),
        new_chat_member=SimpleNamespace(status=ChatMemberStatus.MEMBER, user=user()),
        date=datetime.now(timezone.utc),
        via_join_request=True,
        invite_link=None,
    )

    await on_join(event, guard, registry)  # type: ignore[arg-type]

    assert "restrict_chat_member" not in bot.names()
    assert await storage.get(CHAT_ID, 777) is None
