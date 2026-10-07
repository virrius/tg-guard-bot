from __future__ import annotations

import logging
from datetime import datetime, timezone

from aiogram import Router
from aiogram.enums import ChatMemberStatus, ChatType
from aiogram.filters.chat_member_updated import (
    ChatMemberUpdatedFilter,
    JOIN_TRANSITION,
    LEAVE_TRANSITION,
)
from aiogram.types import ChatMemberUpdated

from ..gate import Gate
from ..registry import Registry

log = logging.getLogger(__name__)
router = Router(name="membership")

# Событие о входе, накопившееся за простой, капчу не поднимает: показывать её
# человеку, который уже час сидит в чате, поздно и незачем.
STARTED_AT = datetime.now(timezone.utc)

_GROUPS = {ChatType.GROUP, ChatType.SUPERGROUP}
_PRIVILEGED = {ChatMemberStatus.ADMINISTRATOR, ChatMemberStatus.CREATOR}


async def _watched(event: ChatMemberUpdated, registry: Registry) -> bool:
    return event.chat.type in _GROUPS and await registry.allows(event.chat.id)


def _fresh(event: ChatMemberUpdated) -> bool:
    date = getattr(event, "date", None)
    return date is None or date >= STARTED_AT


def _joined(member: object) -> bool:
    """Вернувшийся с прошлым ограничением приходит как restricted, а не member."""
    status = getattr(member, "status", None)
    if status == ChatMemberStatus.MEMBER:
        return True
    return status == ChatMemberStatus.RESTRICTED and bool(getattr(member, "is_member", False))


def _via_request(event: ChatMemberUpdated) -> bool:
    """Заявку одобрил админ или сам бот после капчи — второй раз не проверяем."""
    link = getattr(event, "invite_link", None)
    return bool(getattr(event, "via_join_request", False)) or bool(
        link is not None and link.creates_join_request
    )


@router.chat_member(ChatMemberUpdatedFilter(JOIN_TRANSITION))
async def on_join(event: ChatMemberUpdated, gate: Gate, registry: Registry) -> None:
    if not await _watched(event, registry):
        return
    if not _joined(event.new_chat_member):
        return
    if not _fresh(event):
        log.info("вход %s в %s старше запуска — пропускаем", event.new_chat_member.user.id, event.chat.id)
        return

    await registry.remember(event.chat.id, event.chat.title or "")

    user = event.new_chat_member.user
    if _via_request(event):
        log.info("вход по одобренной заявке: %s в %s", user.id, event.chat.id)
        await gate.on_verified_elsewhere(event.chat.id, user.id)
        return

    log.info("вход: %s в %s", user.id, event.chat.id)
    await gate.on_join(event.chat.id, user)


@router.chat_member(ChatMemberUpdatedFilter(LEAVE_TRANSITION))
async def on_leave(event: ChatMemberUpdated, gate: Gate, registry: Registry) -> None:
    if not await _watched(event, registry):
        return
    await gate.on_leave(event.chat.id, event.new_chat_member.user.id)


@router.chat_member()
async def on_manual_clearance(event: ChatMemberUpdated, gate: Gate, registry: Registry) -> None:
    """Админ снял ограничение или выдал права сам — карантин закрываем."""
    if not await _watched(event, registry):
        return

    status = event.new_chat_member.status
    was_restricted = event.old_chat_member.status == ChatMemberStatus.RESTRICTED
    if status in _PRIVILEGED or (status == ChatMemberStatus.MEMBER and was_restricted):
        await gate.on_verified_elsewhere(event.chat.id, event.new_chat_member.user.id)
