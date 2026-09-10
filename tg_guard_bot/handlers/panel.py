from __future__ import annotations

import html
import logging

from aiogram import Bot, F, Router
from aiogram.dispatcher.event.bases import SkipHandler
from aiogram.enums import ChatMemberStatus, ChatType
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import Command
from aiogram.types import (
    CallbackQuery,
    ChatMemberUpdated,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
    User,
)
from aiogram.utils.keyboard import InlineKeyboardBuilder

from ..callback import PanelCB
from ..config import Config
from ..gate import Gate
from ..registry import Registry, Rights
from ..storage import ChatEntry

log = logging.getLogger(__name__)
router = Router(name="panel")

GROUPS = {ChatType.GROUP, ChatType.SUPERGROUP}
PRESENT = frozenset(
    {ChatMemberStatus.MEMBER, ChatMemberStatus.ADMINISTRATOR, ChatMemberStatus.CREATOR}
)
GONE = frozenset({ChatMemberStatus.LEFT, ChatMemberStatus.KICKED})

NOTICE_ACTIONS = {"hide_join": "Сообщения о вступлении", "hide_leave": "Сообщения об уходе"}

EMPTY_PANEL = (
    "<b>Групп пока нет</b>\n\n"
    "Добавьте бота в группу и сделайте администратором с правами «блокировка "
    "участников» и «удаление сообщений». Группа появится здесь сама."
)


def _title(entry: ChatEntry) -> str:
    return entry.title or str(entry.chat_id)


def _mark(entry: ChatEntry, rights: Rights) -> str:
    if not entry.enabled:
        return "⛔"
    return "✅" if rights.ok else "⚠️"


def _state(entry: ChatEntry, rights: Rights) -> str:
    if not entry.enabled:
        return "охрана выключена"
    if not rights.known:
        return "охрана включена, права бота проверить не удалось"
    if not rights.ok:
        return "охрана включена, но не хватает прав: " + ", ".join(rights.missing)
    return "охрана включена, прав достаточно"


def _button(entry: ChatEntry) -> InlineKeyboardButton:
    action = "Выключить" if entry.enabled else "Включить"
    name = _title(entry)
    if len(name) > 24:
        name = name[:23] + "…"
    return InlineKeyboardButton(
        text=f"{action}: {name}",
        callback_data=PanelCB(action="toggle", chat_id=entry.chat_id).pack(),
    )


def _notice_buttons(entry: ChatEntry) -> list[InlineKeyboardButton]:
    return [
        InlineKeyboardButton(
            text=f"Вступления: {'скрыты' if entry.hide_join else 'видны'}",
            callback_data=PanelCB(action="hide_join", chat_id=entry.chat_id).pack(),
        ),
        InlineKeyboardButton(
            text=f"Уходы: {'скрыты' if entry.hide_leave else 'видны'}",
            callback_data=PanelCB(action="hide_leave", chat_id=entry.chat_id).pack(),
        ),
    ]


def _refresh() -> InlineKeyboardButton:
    return InlineKeyboardButton(
        text="\U0001f504 Обновить",
        callback_data=PanelCB(action="refresh", chat_id=0).pack(),
    )


async def _describe(registry: Registry, entry: ChatEntry) -> str:
    rights = await registry.rights(entry.chat_id)
    return (
        f"{_mark(entry, rights)} <b>{html.escape(_title(entry))}</b>\n"
        f"<code>{entry.chat_id}</code> — {_state(entry, rights)}"
    )


async def render(registry: Registry, user_id: int) -> tuple[str, InlineKeyboardMarkup | None]:
    entries = await registry.manageable(user_id)
    if not entries:
        return EMPTY_PANEL, None

    blocks = ["<b>Группы бота</b>"]
    builder = InlineKeyboardBuilder()
    for entry in entries:
        blocks.append(await _describe(registry, entry))
        builder.row(_button(entry))
        builder.row(*_notice_buttons(entry))
    builder.row(_refresh())
    return "\n\n".join(blocks), builder.as_markup()


async def render_one(registry: Registry, entry: ChatEntry) -> tuple[str, InlineKeyboardMarkup]:
    builder = InlineKeyboardBuilder()
    builder.row(_button(entry))
    builder.row(*_notice_buttons(entry))
    return await _describe(registry, entry), builder.as_markup()


@router.my_chat_member(F.chat.type.in_(GROUPS))
async def on_bot_membership(
    event: ChatMemberUpdated, bot: Bot, registry: Registry, config: Config
) -> None:
    status = event.new_chat_member.status
    actor = event.from_user

    if status in GONE:
        await registry.forget(event.chat.id)
        log.info("бота убрали из %s", event.chat.id)
        return
    if status not in PRESENT:
        return

    if config.owner_ids and (actor is None or not config.owns(actor.id)):
        log.warning("бота добавили в %s мимо владельцев — выходим", event.chat.id)
        await registry.leave(event.chat.id)
        return

    entry = await registry.remember(
        event.chat.id, event.chat.title or "", actor.id if actor else None
    )
    log.info("группа подключена: %s (%s)", entry.chat_id, _title(entry))
    await _greet(bot, registry, entry, actor)


async def _greet(bot: Bot, registry: Registry, entry: ChatEntry, actor: User | None) -> None:
    if actor is None or actor.is_bot:
        return

    rights = await registry.rights(entry.chat_id)
    lines = [f"Группа <b>{html.escape(_title(entry))}</b> подключена."]
    if rights.ok:
        lines.append("Новые участники проходят капчу. Управление — /chats.")
    else:
        lines.append(
            "Пока не хватает прав: "
            + ", ".join(rights.missing)
            + ". Без них капча не сработает. Проверить — /chats."
        )

    try:
        await bot.send_message(chat_id=actor.id, text="\n\n".join(lines))
    except TelegramAPIError as error:
        log.info("не удалось написать в личку %s: %s", actor.id, error)


@router.message(Command("start", "chats"), F.chat.type == ChatType.PRIVATE)
async def private_panel(message: Message, registry: Registry) -> None:
    if message.from_user is None:
        return
    text, keyboard = await render(registry, message.from_user.id)
    await message.answer(text, reply_markup=keyboard)


async def _may_manage_here(message: Message, registry: Registry) -> bool:
    """Анонимный админ приходит от имени группы, а не от своего id."""
    if message.sender_chat is not None:
        return message.sender_chat.id == message.chat.id
    if message.from_user is None:
        return False
    return await registry.may_manage(message.chat.id, message.from_user.id)


@router.message(Command("guard"), F.chat.type.in_(GROUPS))
async def group_panel(message: Message, registry: Registry) -> None:
    """Панель для одной группы — на случай, когда личка бота недоступна."""
    if not await _may_manage_here(message, registry):
        raise SkipHandler

    entry = await registry.entry(message.chat.id)
    if entry is None:
        entry = await registry.remember(message.chat.id, message.chat.title or "")
    text, keyboard = await render_one(registry, entry)
    await message.reply(text, reply_markup=keyboard)


@router.callback_query(PanelCB.filter())
async def on_panel_action(
    query: CallbackQuery, callback_data: PanelCB, registry: Registry, gate: Gate
) -> None:
    if callback_data.action == "refresh":
        await _redraw(query, registry, None)
        await query.answer("Обновлено.")
        return

    if not await registry.may_manage(callback_data.chat_id, query.from_user.id):
        await query.answer("Нужны права администратора в этой группе.", show_alert=True)
        return

    entry = await registry.entry(callback_data.chat_id)
    if entry is None:
        await query.answer("Группа больше не подключена.", show_alert=True)
        return

    if callback_data.action in NOTICE_ACTIONS:
        value = not getattr(entry, callback_data.action)
        await registry.set_flag(entry.chat_id, callback_data.action, value)
        await _redraw(query, registry, entry.chat_id)
        what = NOTICE_ACTIONS[callback_data.action]
        await query.answer(f"{what} {'скрыты' if value else 'видны'}.")
        return

    enabled = not entry.enabled
    await registry.set_flag(entry.chat_id, "enabled", enabled)
    released = 0 if enabled else await gate.release_all(entry.chat_id)

    await _redraw(query, registry, entry.chat_id)
    note = "Охрана включена." if enabled else "Охрана выключена."
    if released:
        note += f" Выпущено с капчи: {released}."
    await query.answer(note)


async def _redraw(query: CallbackQuery, registry: Registry, chat_id: int | None) -> None:
    message = query.message
    if message is None:
        return

    if message.chat.type == ChatType.PRIVATE or chat_id is None:
        text, keyboard = await render(registry, query.from_user.id)
    else:
        entry = await registry.entry(chat_id)
        if entry is None:
            text, keyboard = "Группа больше не подключена.", None
        else:
            text, keyboard = await render_one(registry, entry)

    try:
        await message.edit_text(text, reply_markup=keyboard)
    except TelegramAPIError as error:
        log.debug("панель не перерисовалась: %s", error)
