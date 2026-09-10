from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest
from aiogram.dispatcher.event.bases import SkipHandler
from aiogram.enums import ChatMemberStatus, ChatType

from tg_guard_bot.callback import PanelCB
from tg_guard_bot.gate import Gate
from tg_guard_bot.handlers.panel import (
    EMPTY_PANEL,
    group_panel,
    on_bot_membership,
    on_panel_action,
    private_panel,
)
from tg_guard_bot.storage import Storage
from tests.test_gate import CHAT_ID, FakeBot, make_config, make_registry, user

OTHER_CHAT_ID = -1005555555555
ADDER_ID = 1000
STRANGER_ID = 2000


class FakeMembership:
    def __init__(self, status: ChatMemberStatus, *, actor_id: int | None = ADDER_ID) -> None:
        self.chat = SimpleNamespace(id=CHAT_ID, type=ChatType.SUPERGROUP, title="Комментарии")
        self.new_chat_member = SimpleNamespace(status=status)
        self.from_user = (
            None if actor_id is None else SimpleNamespace(id=actor_id, is_bot=False)
        )


class FakeAnswerable:
    def __init__(self, *, chat_type: ChatType = ChatType.PRIVATE, user_id: int = ADDER_ID) -> None:
        self.chat = SimpleNamespace(id=user_id, type=chat_type)
        self.from_user = SimpleNamespace(id=user_id, is_bot=False)
        self.texts: list[str] = []

    async def answer(self, text: str, **kwargs: object) -> None:
        self.texts.append(text)

    async def edit_text(self, text: str, **kwargs: object) -> None:
        self.texts.append(text)


class FakeGroupMessage:
    def __init__(self, *, sender_chat_id: int | None = None, user_id: int = ADDER_ID) -> None:
        self.chat = SimpleNamespace(id=CHAT_ID, type=ChatType.SUPERGROUP, title="Комментарии")
        self.from_user = SimpleNamespace(id=user_id, is_bot=False)
        self.sender_chat = (
            None if sender_chat_id is None else SimpleNamespace(id=sender_chat_id)
        )
        self.replies: list[str] = []

    async def reply(self, text: str, **kwargs: object) -> None:
        self.replies.append(text)


class FakeQuery:
    def __init__(self, *, user_id: int = ADDER_ID, chat_type: ChatType = ChatType.PRIVATE) -> None:
        self.from_user = SimpleNamespace(id=user_id, is_bot=False)
        self.message = FakeAnswerable(chat_type=chat_type, user_id=user_id)
        self.alerts: list[str] = []

    async def answer(self, text: str, **kwargs: object) -> None:
        self.alerts.append(text)


@pytest.fixture
async def env(tmp_path: Path):
    db_path = tmp_path / "panel.sqlite3"
    storage = Storage(db_path)
    await storage.open()
    bot = FakeBot()
    config = make_config(db_path, guarded_chats=frozenset())
    yield SimpleNamespace(
        bot=bot,
        storage=storage,
        config=config,
        gate=Gate(bot, config, storage),
        registry=make_registry(bot, storage, config),
    )
    await storage.close()


@pytest.mark.asyncio
async def test_unknown_chat_is_guarded_out_of_the_box(env) -> None:
    assert await env.registry.allows(OTHER_CHAT_ID) is True


@pytest.mark.asyncio
async def test_env_allowlist_still_wins(tmp_path: Path) -> None:
    storage = Storage(tmp_path / "allowlist.sqlite3")
    await storage.open()
    bot = FakeBot()
    config = make_config(tmp_path / "allowlist.sqlite3")  # guarded_chats = {CHAT_ID}
    registry = make_registry(bot, storage, config)

    assert await registry.allows(CHAT_ID) is True
    assert await registry.allows(OTHER_CHAT_ID) is False
    await storage.close()


@pytest.mark.asyncio
async def test_adding_bot_registers_chat_and_writes_to_adder(env) -> None:
    await on_bot_membership(
        FakeMembership(ChatMemberStatus.ADMINISTRATOR), env.bot, env.registry, env.config
    )

    entry = await env.registry.entry(CHAT_ID)
    assert entry is not None
    assert entry.title == "Комментарии"
    assert entry.enabled is True
    assert entry.added_by == ADDER_ID

    greeting = [kwargs for name, kwargs in env.bot.calls if name == "send_message"]
    assert greeting and greeting[0]["chat_id"] == ADDER_ID


@pytest.mark.asyncio
async def test_removing_bot_forgets_chat_and_clears_quarantine(env) -> None:
    await env.gate.on_join(CHAT_ID, user())
    assert await env.storage.get(CHAT_ID, 777) is not None

    await on_bot_membership(
        FakeMembership(ChatMemberStatus.KICKED), env.bot, env.registry, env.config
    )

    assert await env.registry.entry(CHAT_ID) is None
    assert await env.storage.get(CHAT_ID, 777) is None


@pytest.mark.asyncio
async def test_stranger_cannot_plug_the_bot_into_a_group_when_owners_are_set(tmp_path: Path) -> None:
    storage = Storage(tmp_path / "owners.sqlite3")
    await storage.open()
    bot = FakeBot()
    config = make_config(
        tmp_path / "owners.sqlite3", guarded_chats=frozenset(), owner_ids=frozenset({ADDER_ID})
    )
    registry = make_registry(bot, storage, config)

    await on_bot_membership(
        FakeMembership(ChatMemberStatus.ADMINISTRATOR, actor_id=STRANGER_ID), bot, registry, config
    )

    assert "leave_chat" in bot.names()
    assert await registry.entry(CHAT_ID) is None
    await storage.close()


@pytest.mark.asyncio
async def test_disabling_a_chat_stops_the_gate_and_releases_pending(env) -> None:
    await on_bot_membership(
        FakeMembership(ChatMemberStatus.ADMINISTRATOR), env.bot, env.registry, env.config
    )
    await env.gate.on_join(CHAT_ID, user())
    assert await env.storage.get(CHAT_ID, 777) is not None

    query = FakeQuery()
    await on_panel_action(
        query, PanelCB(action="toggle", chat_id=CHAT_ID), env.registry, env.gate
    )

    entry = await env.registry.entry(CHAT_ID)
    assert entry is not None and entry.enabled is False
    assert await env.registry.allows(CHAT_ID) is False
    assert await env.storage.get(CHAT_ID, 777) is None
    assert "Выпущено с капчи: 1" in query.alerts[0]


@pytest.mark.asyncio
async def test_toggle_is_reversible(env) -> None:
    await env.registry.remember(CHAT_ID, "Комментарии")

    for expected in (False, True):
        query = FakeQuery()
        await on_panel_action(
            query, PanelCB(action="toggle", chat_id=CHAT_ID), env.registry, env.gate
        )
        entry = await env.registry.entry(CHAT_ID)
        assert entry is not None and entry.enabled is expected


@pytest.mark.asyncio
async def test_non_admin_cannot_toggle(env) -> None:
    await env.registry.remember(CHAT_ID, "Комментарии")
    env.bot.members[STRANGER_ID] = SimpleNamespace(status=ChatMemberStatus.MEMBER)

    query = FakeQuery(user_id=STRANGER_ID)
    await on_panel_action(
        query, PanelCB(action="toggle", chat_id=CHAT_ID), env.registry, env.gate
    )

    entry = await env.registry.entry(CHAT_ID)
    assert entry is not None and entry.enabled is True
    assert "администратора" in query.alerts[0]


@pytest.mark.asyncio
async def test_panel_lists_only_chats_the_user_administers(env) -> None:
    await env.registry.remember(CHAT_ID, "Своя группа")
    await env.registry.remember(OTHER_CHAT_ID, "Чужая группа")

    async def get_chat_member(**kwargs: object) -> SimpleNamespace:
        if kwargs["chat_id"] == OTHER_CHAT_ID and kwargs["user_id"] == ADDER_ID:
            return SimpleNamespace(status=ChatMemberStatus.LEFT)
        return env.bot.admin

    env.bot.get_chat_member = get_chat_member  # type: ignore[method-assign]

    message = FakeAnswerable()
    await private_panel(message, env.registry)

    assert "Своя группа" in message.texts[0]
    assert "Чужая группа" not in message.texts[0]


@pytest.mark.asyncio
async def test_panel_without_chats_explains_what_to_do(env) -> None:
    message = FakeAnswerable()
    await private_panel(message, env.registry)

    assert message.texts == [EMPTY_PANEL]


@pytest.mark.asyncio
async def test_panel_warns_about_missing_rights(env) -> None:
    await env.registry.remember(CHAT_ID, "Комментарии")
    env.bot.members[env.bot.id] = SimpleNamespace(
        status=ChatMemberStatus.ADMINISTRATOR,
        can_restrict_members=False,
        can_delete_messages=True,
        can_manage_tags=False,
    )

    message = FakeAnswerable()
    await private_panel(message, env.registry)

    assert "не хватает прав: блокировка участников" in message.texts[0]


@pytest.mark.asyncio
async def test_re_adding_the_bot_keeps_the_switch_off(env) -> None:
    await env.registry.remember(CHAT_ID, "Комментарии")
    await env.registry.set_flag(CHAT_ID, "enabled", False)

    await on_bot_membership(
        FakeMembership(ChatMemberStatus.ADMINISTRATOR), env.bot, env.registry, env.config
    )

    entry = await env.registry.entry(CHAT_ID)
    assert entry is not None and entry.enabled is False


@pytest.mark.asyncio
async def test_anonymous_owner_gets_the_group_panel(env) -> None:
    """Анонимный админ пишет от имени группы — свой id в апдейт не попадает."""
    message = FakeGroupMessage(sender_chat_id=CHAT_ID)

    await group_panel(message, env.registry)

    assert message.replies and "Комментарии" in message.replies[0]
    assert await env.registry.entry(CHAT_ID) is not None


@pytest.mark.asyncio
async def test_post_on_behalf_of_another_chat_is_not_an_admin(env) -> None:
    message = FakeGroupMessage(sender_chat_id=OTHER_CHAT_ID)

    with pytest.raises(SkipHandler):
        await group_panel(message, env.registry)

    assert message.replies == []


@pytest.mark.asyncio
async def test_plain_member_does_not_swallow_the_command(env) -> None:
    """Не-админу панель не отвечает и уступает следующему хендлеру."""
    env.bot.members[STRANGER_ID] = SimpleNamespace(status=ChatMemberStatus.MEMBER)
    message = FakeGroupMessage(user_id=STRANGER_ID)

    with pytest.raises(SkipHandler):
        await group_panel(message, env.registry)

    assert message.replies == []


@pytest.mark.asyncio
async def test_anonymous_admin_may_press_panel_buttons(env) -> None:
    from tg_guard_bot.registry import ANONYMOUS_ADMIN_ID

    await env.registry.remember(CHAT_ID, "Комментарии")
    query = FakeQuery(user_id=ANONYMOUS_ADMIN_ID, chat_type=ChatType.SUPERGROUP)

    await on_panel_action(
        query, PanelCB(action="toggle", chat_id=CHAT_ID), env.registry, env.gate
    )

    entry = await env.registry.entry(CHAT_ID)
    assert entry is not None and entry.enabled is False


@pytest.mark.asyncio
async def test_returning_restricted_member_is_gated(env) -> None:
    """С прошлым ограничением Telegram отдаёт restricted, а не member."""
    from tg_guard_bot.handlers.membership import on_join

    event = SimpleNamespace(
        chat=SimpleNamespace(id=CHAT_ID, type=ChatType.SUPERGROUP, title="Комментарии"),
        new_chat_member=SimpleNamespace(
            status=ChatMemberStatus.RESTRICTED,
            is_member=True,
            user=user(),
        ),
    )

    await on_join(event, env.gate, env.registry)

    assert await env.storage.get(CHAT_ID, 777) is not None


@pytest.mark.asyncio
async def test_banned_user_is_not_gated(env) -> None:
    from tg_guard_bot.handlers.membership import on_join

    event = SimpleNamespace(
        chat=SimpleNamespace(id=CHAT_ID, type=ChatType.SUPERGROUP, title="Комментарии"),
        new_chat_member=SimpleNamespace(
            status=ChatMemberStatus.RESTRICTED,
            is_member=False,
            user=user(),
        ),
    )

    await on_join(event, env.gate, env.registry)

    assert await env.storage.get(CHAT_ID, 777) is None


@pytest.mark.asyncio
async def test_notice_buttons_flip_per_chat(env) -> None:
    await env.registry.remember(CHAT_ID, "Комментарии")

    for action, field in (("hide_join", "hide_join"), ("hide_leave", "hide_leave")):
        query = FakeQuery()
        await on_panel_action(
            query, PanelCB(action=action, chat_id=CHAT_ID), env.registry, env.gate
        )
        entry = await env.registry.entry(CHAT_ID)
        assert entry is not None and getattr(entry, field) is False
        assert "видны" in query.alerts[0]

    entry = await env.registry.entry(CHAT_ID)
    assert entry is not None and entry.enabled is True


@pytest.mark.asyncio
async def test_notice_flags_survive_re_adding_the_bot(env) -> None:
    await env.registry.remember(CHAT_ID, "Комментарии")
    await env.registry.set_flag(CHAT_ID, "hide_leave", False)

    await on_bot_membership(
        FakeMembership(ChatMemberStatus.ADMINISTRATOR), env.bot, env.registry, env.config
    )

    entry = await env.registry.entry(CHAT_ID)
    assert entry is not None and entry.hide_leave is False
