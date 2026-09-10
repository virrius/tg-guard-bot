from __future__ import annotations

import time

from aiogram import Bot
from aiogram.types import ChatPermissions

MUTED = ChatPermissions(
    can_send_messages=False,
    can_send_audios=False,
    can_send_documents=False,
    can_send_photos=False,
    can_send_videos=False,
    can_send_video_notes=False,
    can_send_voice_notes=False,
    can_send_polls=False,
    can_send_other_messages=False,
    can_add_web_page_previews=False,
    can_react_to_messages=False,
    can_edit_tag=False,
    can_change_info=False,
    can_invite_users=False,
    can_pin_messages=False,
    can_manage_topics=False,
)

FALLBACK_DEFAULTS = ChatPermissions(
    can_send_messages=True,
    can_send_audios=True,
    can_send_documents=True,
    can_send_photos=True,
    can_send_videos=True,
    can_send_video_notes=True,
    can_send_voice_notes=True,
    can_send_polls=True,
    can_send_other_messages=True,
    can_add_web_page_previews=True,
    can_react_to_messages=True,
    can_edit_tag=False,
    can_change_info=False,
    can_invite_users=True,
    can_pin_messages=False,
    can_manage_topics=False,
)


class DefaultPermissionsCache:
    """Права чата по умолчанию — их возвращают участнику после капчи."""

    def __init__(self, bot: Bot, ttl: float = 300.0) -> None:
        self._bot = bot
        self._ttl = ttl
        self._cache: dict[int, tuple[float, ChatPermissions]] = {}

    async def get(self, chat_id: int) -> ChatPermissions:
        cached = self._cache.get(chat_id)
        now = time.monotonic()
        if cached and now - cached[0] < self._ttl:
            return cached[1]

        chat = await self._bot.get_chat(chat_id)
        permissions = chat.permissions or FALLBACK_DEFAULTS
        self._cache[chat_id] = (now, permissions)
        return permissions

    def invalidate(self, chat_id: int) -> None:
        self._cache.pop(chat_id, None)
