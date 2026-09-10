from __future__ import annotations

import logging

from aiogram import Bot, F, Router
from aiogram.enums import ChatType
from aiogram.exceptions import TelegramAPIError
from aiogram.types import Message

from ..config import Config
from ..gate import Gate
from ..registry import Registry

log = logging.getLogger(__name__)
router = Router(name="moderation")

GROUPS = {ChatType.GROUP, ChatType.SUPERGROUP}


async def _erase(message: Message) -> None:
    try:
        await message.delete()
    except TelegramAPIError as error:
        log.debug("не удалось удалить сообщение: %s", error)


@router.message(F.left_chat_member | F.new_chat_members, F.chat.type.in_(GROUPS))
async def hide_service_notice(
    message: Message, bot: Bot, registry: Registry, config: Config
) -> None:
    """Служебные строки. Свои исключения убираем всегда, остальное — как решила группа."""
    if not await registry.allows(message.chat.id):
        return

    entry = await registry.entry(message.chat.id)
    if message.left_chat_member is not None:
        by_us = message.from_user is not None and message.from_user.id == bot.id
        hide = entry.hide_leave if entry is not None else config.hide_leave_messages
        if not (by_us or hide):
            return
    else:
        hide = entry.hide_join if entry is not None else config.hide_join_messages
        if not hide:
            return

    await _erase(message)


@router.message(F.chat.type.in_(GROUPS))
async def drop_unverified(message: Message, gate: Gate, registry: Registry) -> None:
    """Второй рубеж: у кого открыта капча, у того сообщения удаляются. Остальные
    запоминаются на полминуты — карантин может открыться уже после сообщения."""
    if not await registry.allows(message.chat.id):
        return
    if message.is_automatic_forward or message.sender_chat is not None:
        return
    if message.from_user is None or message.from_user.is_bot:
        return

    gate.remember(message.chat.id, message.from_user.id, message.message_id)
    if not await gate.is_pending(message.chat.id, message.from_user.id):
        return

    await _erase(message)
