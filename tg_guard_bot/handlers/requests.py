from __future__ import annotations

import logging

from aiogram import Router
from aiogram.enums import ChatType
from aiogram.types import ChatJoinRequest

from ..gate import Gate
from ..registry import Registry

log = logging.getLogger(__name__)
router = Router(name="requests")

_GROUPS = {ChatType.GROUP, ChatType.SUPERGROUP}


@router.chat_join_request()
async def on_request(request: ChatJoinRequest, gate: Gate, registry: Registry) -> None:
    if request.chat.type not in _GROUPS or not await registry.allows(request.chat.id):
        return

    await registry.remember(request.chat.id, request.chat.title or "")

    user = request.from_user
    log.info("заявка: %s в %s", user.id, request.chat.id)
    await gate.on_request(request.chat.id, request.chat.title or "", user, request.user_chat_id)
