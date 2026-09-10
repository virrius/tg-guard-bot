from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest
from aiogram.enums import ChatMemberStatus, ChatType
from aiogram.exceptions import TelegramForbiddenError
from aiogram.types import User

from tg_guard_bot.gate import Gate
from tg_guard_bot.handlers.moderation import drop_unverified, hide_service_notice
from tg_guard_bot.storage import Storage
from tests.test_gate import CHAT_ID, FakeBot, make_config, make_registry, user

CHANNEL_ID = -1009876543210
TELEGRAM_SERVICE_ID = 777000


class FakeMessage:
    def __init__(
        self,
        *,
        from_user: User | None,
        sender_chat: SimpleNamespace | None = None,
        is_automatic_forward: bool = False,
        forward_origin: SimpleNamespace | None = None,
        chat_id: int = CHAT_ID,
        left_chat_member: User | None = None,
        new_chat_members: list[User] | None = None,
        message_id: int = 1,
    ) -> None:
        self.message_id = message_id
        self.chat = SimpleNamespace(id=chat_id, type=ChatType.SUPERGROUP)
        self.from_user = from_user
        self.sender_chat = sender_chat
        self.is_automatic_forward = is_automatic_forward
        self.forward_origin = forward_origin
        self.left_chat_member = left_chat_member
        self.new_chat_members = new_chat_members
        self.deleted = False

    async def delete(self) -> bool:
        self.deleted = True
        return True


@pytest.fixture
async def guard(tmp_path: Path):
    db_path = tmp_path / "moderation.sqlite3"
    storage = Storage(db_path)
    await storage.open()
    bot = FakeBot()
    config = make_config(db_path)
    yield Gate(bot, config, storage), bot, storage, make_registry(bot, storage, config)
    await storage.close()


@pytest.mark.asyncio
async def test_channel_autoforward_is_never_deleted(guard) -> None:
    gate, _, _, registry = guard
    message = FakeMessage(
        from_user=User(id=TELEGRAM_SERVICE_ID, is_bot=False, first_name="Telegram"),
        sender_chat=SimpleNamespace(id=CHANNEL_ID),
        is_automatic_forward=True,
    )

    await drop_unverified(message, gate, registry)

    assert message.deleted is False


@pytest.mark.asyncio
async def test_post_on_behalf_of_channel_is_never_deleted(guard) -> None:
    gate, _, storage, registry = guard
    await gate.on_join(CHAT_ID, user())
    assert await storage.get(CHAT_ID, 777) is not None

    message = FakeMessage(from_user=user(), sender_chat=SimpleNamespace(id=CHANNEL_ID))

    await drop_unverified(message, gate, registry)

    assert message.deleted is False


@pytest.mark.asyncio
async def test_autoforward_of_a_user_post_is_never_deleted(guard) -> None:
    """Пост канала сам может быть пересылом чужого сообщения. Автор пересыла в
    forward_origin, но отправителем остаётся канал — гейт его не касается."""
    gate, _, storage, registry = guard
    author = User(id=777, is_bot=False, first_name="Тест")
    await gate.on_join(CHAT_ID, author)
    assert await storage.get(CHAT_ID, author.id) is not None

    message = FakeMessage(
        from_user=User(id=TELEGRAM_SERVICE_ID, is_bot=False, first_name="Telegram"),
        sender_chat=SimpleNamespace(id=CHANNEL_ID),
        is_automatic_forward=True,
        forward_origin=SimpleNamespace(type="user", sender_user=author),
    )

    await drop_unverified(message, gate, registry)

    assert message.deleted is False


@pytest.mark.asyncio
async def test_pending_user_forwarding_someone_is_deleted(guard) -> None:
    """Пересыл, сделанный самим непроверенным участником, — обычное его сообщение."""
    gate, _, _, registry = guard
    await gate.on_join(CHAT_ID, user())

    message = FakeMessage(
        from_user=user(),
        forward_origin=SimpleNamespace(type="user", sender_user=User(id=999, is_bot=False, first_name="Чужой")),
    )

    await drop_unverified(message, gate, registry)

    assert message.deleted is True


@pytest.mark.asyncio
async def test_pending_user_message_is_deleted(guard) -> None:
    gate, _, storage, registry = guard
    await gate.on_join(CHAT_ID, user())
    assert await storage.get(CHAT_ID, 777) is not None

    message = FakeMessage(from_user=user())

    await drop_unverified(message, gate, registry)

    assert message.deleted is True


@pytest.mark.asyncio
async def test_verified_user_message_survives(guard) -> None:
    gate, _, _, registry = guard
    message = FakeMessage(from_user=user(555))

    await drop_unverified(message, gate, registry)

    assert message.deleted is False


@pytest.mark.asyncio
async def test_service_and_channel_accounts_are_not_gated(guard) -> None:
    gate, bot, storage, registry = guard

    await gate.on_join(CHAT_ID, User(id=TELEGRAM_SERVICE_ID, is_bot=False, first_name="Telegram"))
    await gate.on_join(CHAT_ID, User(id=CHANNEL_ID, is_bot=False, first_name="Канал"))
    await gate.on_join(CHAT_ID, User(id=136817688, is_bot=True, first_name="Channel_Bot"))

    assert bot.calls == []
    assert await storage.get(CHAT_ID, TELEGRAM_SERVICE_ID) is None


@pytest.mark.asyncio
async def test_kick_notice_from_the_bot_is_hidden(guard) -> None:
    gate, bot, _, registry = guard
    message = FakeMessage(
        from_user=User(id=bot.id, is_bot=True, first_name="guardBot"),
        left_chat_member=user(),
    )

    await hide_service_notice(message, bot, registry, make_config(Path("unused")))

    assert message.deleted is True


@pytest.mark.asyncio
async def test_leave_notice_follows_the_setting(guard) -> None:
    gate, bot, storage, registry = guard
    await storage.remember_chat(CHAT_ID, "Комментарии", hide_leave=False)

    kept = FakeMessage(from_user=user(), left_chat_member=user())
    await hide_service_notice(kept, bot, registry, make_config(Path("unused")))
    assert kept.deleted is False

    await registry.set_flag(CHAT_ID, "hide_leave", True)
    hidden = FakeMessage(from_user=user(), left_chat_member=user())
    await hide_service_notice(hidden, bot, registry, make_config(Path("unused")))
    assert hidden.deleted is True


@pytest.mark.asyncio
async def test_own_kick_notice_is_hidden_even_when_leaves_are_visible(guard) -> None:
    gate, bot, storage, registry = guard
    await storage.remember_chat(CHAT_ID, "Комментарии", hide_leave=False)

    message = FakeMessage(
        from_user=User(id=bot.id, is_bot=True, first_name="guardBot"),
        left_chat_member=user(),
    )
    await hide_service_notice(message, bot, registry, make_config(Path("unused")))

    assert message.deleted is True


@pytest.mark.asyncio
async def test_join_notice_follows_the_setting(guard) -> None:
    gate, bot, storage, registry = guard
    newcomer = user(808)
    await storage.remember_chat(CHAT_ID, "Комментарии", hide_join=True)

    hidden = FakeMessage(from_user=newcomer, new_chat_members=[newcomer])
    await hide_service_notice(hidden, bot, registry, make_config(Path("unused")))
    assert hidden.deleted is True

    await registry.set_flag(CHAT_ID, "hide_join", False)
    kept = FakeMessage(from_user=newcomer, new_chat_members=[newcomer])
    await hide_service_notice(kept, bot, registry, make_config(Path("unused")))
    assert kept.deleted is False


@pytest.mark.asyncio
async def test_message_written_before_the_quarantine_is_purged(guard) -> None:
    """Сообщение может дойти до бота раньше события о входе."""
    gate, bot, storage, registry = guard
    early = FakeMessage(from_user=user(), message_id=555)

    await drop_unverified(early, gate, registry)
    assert early.deleted is False

    await gate.on_join(CHAT_ID, user())

    purged = [kwargs for name, kwargs in bot.calls if name == "delete_message"]
    assert purged and purged[0]["message_id"] == 555
    assert await storage.get(CHAT_ID, 777) is not None


@pytest.mark.asyncio
async def test_quarantine_appears_before_the_restriction_call(guard) -> None:
    """Пока вызов ограничения летит, второй рубеж уже должен знать про карантин."""
    gate, bot, storage, registry = guard
    seen: list[bool] = []

    original = bot.restrict_chat_member

    async def slow_restrict(**kwargs: object) -> bool:
        seen.append(await storage.get(CHAT_ID, 777) is not None)
        return await original(**kwargs)

    bot.restrict_chat_member = slow_restrict  # type: ignore[method-assign]
    await gate.on_join(CHAT_ID, user())

    assert seen and seen[0] is True


@pytest.mark.asyncio
async def test_failed_restriction_leaves_no_quarantine(guard) -> None:
    gate, bot, storage, registry = guard

    async def refuse(**kwargs: object) -> bool:
        raise TelegramForbiddenError(method=None, message="нет прав")

    bot.restrict_chat_member = refuse  # type: ignore[method-assign]
    await gate.on_join(CHAT_ID, user())

    assert await storage.get(CHAT_ID, 777) is None
    assert "send_message" not in bot.names()


@pytest.mark.asyncio
async def test_old_messages_are_forgotten(guard) -> None:
    gate, bot, _, registry = guard
    gate.remember(CHAT_ID, 777, 900)
    gate._recent[0] = (gate._recent[0][0] - 3600, CHAT_ID, 777, 900)

    await gate.on_join(CHAT_ID, user())

    assert [k for n, k in bot.calls if n == "delete_message"] == []
