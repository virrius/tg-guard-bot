from __future__ import annotations

import logging
from dataclasses import dataclass

from aiogram import Bot
from aiogram.enums import ChatMemberStatus
from aiogram.exceptions import TelegramAPIError

from .storage import ChatEntry, Storage

log = logging.getLogger(__name__)

ADMIN_STATUSES = frozenset({ChatMemberStatus.ADMINISTRATOR, ChatMemberStatus.CREATOR})


@dataclass(frozen=True)
class Rights:
    """Права бота в чате: без restrict и delete гейт не работает."""

    restrict: bool
    delete: bool
    known: bool = True

    @property
    def ok(self) -> bool:
        return self.restrict and self.delete

    @property
    def missing(self) -> list[str]:
        gaps = []
        if not self.restrict:
            gaps.append("блокировка участников")
        if not self.delete:
            gaps.append("удаление сообщений")
        return gaps


UNKNOWN_RIGHTS = Rights(restrict=False, delete=False, known=False)


class Registry:
    """Какие группы под охраной. Реестр наполняется сам, когда бота добавляют."""

    def __init__(self, bot: Bot, storage: Storage) -> None:
        self._bot = bot
        self._storage = storage

    async def allows(self, chat_id: int) -> bool:
        entry = await self._storage.chat(chat_id)
        return entry is None or entry.enabled

    async def remember(self, chat_id: int, title: str, added_by: int | None = None) -> ChatEntry:
        return await self._storage.remember_chat(chat_id, title, added_by)

    async def forget(self, chat_id: int) -> None:
        await self._storage.forget_chat(chat_id)
        await self._storage.drop_pendings(chat_id)

    async def set_flag(self, chat_id: int, flag: str, value: bool) -> None:
        await self._storage.set_chat_flag(chat_id, flag, value)

    async def entry(self, chat_id: int) -> ChatEntry | None:
        return await self._storage.chat(chat_id)

    async def manageable(self, user_id: int) -> list[ChatEntry]:
        """Чаты, которыми этот человек вправе управлять."""
        allowed = []
        for entry in await self._storage.chats():
            if await self.may_manage(entry.chat_id, user_id):
                allowed.append(entry)
        return allowed

    async def may_manage(self, chat_id: int, user_id: int) -> bool:
        try:
            member = await self._bot.get_chat_member(chat_id=chat_id, user_id=user_id)
        except TelegramAPIError as error:
            log.debug("не удалось проверить права %s в %s: %s", user_id, chat_id, error)
            return False
        return member.status in ADMIN_STATUSES

    async def rights(self, chat_id: int) -> Rights:
        try:
            member = await self._bot.get_chat_member(chat_id=chat_id, user_id=self._bot.id)
        except TelegramAPIError as error:
            log.debug("не удалось узнать права бота в %s: %s", chat_id, error)
            return UNKNOWN_RIGHTS
        if member.status != ChatMemberStatus.ADMINISTRATOR:
            return Rights(restrict=False, delete=False)
        return Rights(
            restrict=bool(getattr(member, "can_restrict_members", False)),
            delete=bool(getattr(member, "can_delete_messages", False)),
        )
