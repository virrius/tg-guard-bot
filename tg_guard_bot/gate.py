from __future__ import annotations

import html
import logging
import time

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest, TelegramForbiddenError
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, User
from aiogram.utils.keyboard import InlineKeyboardBuilder

from .callback import CaptchaCB
from .captcha import Challenge, generate
from .config import Config
from .permissions import MUTED, DefaultPermissionsCache
from .storage import Pending, Storage

log = logging.getLogger(__name__)

# 777000 — служебный аккаунт Telegram, от него приходят автопересылы постов канала.
# 136817688 (Channel_Bot) и 1087968824 (GroupAnonymousBot) отсекаются как боты, но
# перечислены явно: их id встречаются в апдейтах связанной группы.
SERVICE_USER_IDS = frozenset({777000, 136817688, 1087968824})


def mention(user: User) -> str:
    return f'<a href="tg://user?id={user.id}">{html.escape(user.full_name)}</a>'


def _keyboard(chat_id: int, user_id: int, challenge: Challenge) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    for index, option in enumerate(challenge.options):
        builder.add(
            InlineKeyboardButton(
                text=option,
                callback_data=CaptchaCB(chat_id=chat_id, user_id=user_id, option=index).pack(),
            )
        )
    builder.adjust(3)
    return builder.as_markup()


class Gate:
    def __init__(self, bot: Bot, config: Config, storage: Storage) -> None:
        self._bot = bot
        self._config = config
        self._storage = storage
        self._defaults = DefaultPermissionsCache(bot)

    async def on_join(self, chat_id: int, user: User) -> None:
        if user.is_bot or user.id in SERVICE_USER_IDS or user.id < 0:
            return

        if not await self._mute(chat_id, user.id):
            return

        challenge = generate()
        await self._storage.put(chat_id, user.id, challenge.answer, self._config.captcha_timeout)
        await self._set_tag(chat_id, user.id, self._config.unverified_tag)
        await self._send_challenge(chat_id, user, challenge)

    async def on_answer(self, chat_id: int, user: User, option: int) -> tuple[bool, str]:
        """Возвращает (закрыт ли вопрос, текст для всплывающего ответа)."""
        pending = await self._storage.get(chat_id, user.id)
        if pending is None:
            return True, "Проверка уже пройдена или истекла."

        if option == pending.answer:
            await self._pass(pending, user)
            return True, "Проверка пройдена. Доступ открыт."

        attempts = await self._storage.bump_attempts(chat_id, user.id)
        if attempts >= self._config.max_attempts:
            banned = await self._fail(pending, reason="исчерпаны попытки")
            if banned:
                return True, "Проверка провалена окончательно. Доступ в чат закрыт."
            return True, "Проверка не пройдена. Можно зайти заново и попробовать снова."

        return False, f"Неверно. Осталось попыток: {self._config.max_attempts - attempts}."

    async def on_leave(self, chat_id: int, user_id: int) -> None:
        pending = await self._storage.get(chat_id, user_id)
        if pending is None:
            return
        await self._cleanup_message(pending)
        await self._storage.drop(chat_id, user_id)

    async def on_verified_elsewhere(self, chat_id: int, user_id: int) -> None:
        """Админ вручную разблокировал участника — снимаем карантин."""
        pending = await self._storage.get(chat_id, user_id)
        if pending is None:
            return
        await self._cleanup_message(pending)
        await self._storage.drop(chat_id, user_id)
        await self._set_tag(chat_id, user_id, None)

    async def is_pending(self, chat_id: int, user_id: int) -> bool:
        return await self._storage.get(chat_id, user_id) is not None

    async def release(self, chat_id: int, user_id: int) -> None:
        """Снять карантин и вернуть права, не считая это ни успехом, ни провалом."""
        pending = await self._storage.get(chat_id, user_id)
        if pending is not None:
            await self._restore(pending)

    async def release_all(self, chat_id: int) -> int:
        """Гейт для чата выключили — выпускаем всех, кто застрял на капче."""
        pendings = await self._storage.pendings(chat_id)
        for pending in pendings:
            await self._restore(pending)
        return len(pendings)

    async def sweep(self) -> None:
        for pending in await self._storage.expired():
            await self._fail(pending, reason="таймаут")

    async def _pass(self, pending: Pending, user: User) -> None:
        await self._restore(pending)
        log.info("капча пройдена: %s в %s", user.id, pending.chat_id)

    async def _restore(self, pending: Pending) -> None:
        await self._cleanup_message(pending)
        await self._storage.drop(pending.chat_id, pending.user_id)
        await self._storage.reset_strikes(pending.chat_id, pending.user_id)
        await self._set_tag(pending.chat_id, pending.user_id, None)

        permissions = await self._defaults.get(pending.chat_id)
        try:
            await self._bot.restrict_chat_member(
                chat_id=pending.chat_id,
                user_id=pending.user_id,
                permissions=permissions,
                use_independent_chat_permissions=True,
            )
        except TelegramAPIError as error:
            log.warning("не удалось вернуть права %s в %s: %s", pending.user_id, pending.chat_id, error)
            await self._notify_admins(
                f"Не удалось вернуть права участнику <code>{pending.user_id}</code>"
                f" в чате <code>{pending.chat_id}</code>: {html.escape(str(error))}"
            )

    async def _fail(self, pending: Pending, *, reason: str) -> bool:
        """Возвращает True, если участник забанен насовсем."""
        await self._cleanup_message(pending)
        await self._storage.drop(pending.chat_id, pending.user_id)

        strikes = await self._storage.add_strike(
            pending.chat_id, pending.user_id, self._config.strike_ttl_seconds
        )
        banned = strikes >= self._config.ban_after_failures

        if banned:
            await self._ban(pending.chat_id, pending.user_id)
            await self._storage.reset_strikes(pending.chat_id, pending.user_id)
            await self._notify_admins(
                f"Участник <code>{pending.user_id}</code> забанен в чате"
                f" <code>{pending.chat_id}</code>: {strikes} проваленных проверок."
            )
        else:
            await self._kick(pending.chat_id, pending.user_id)
            await self._unmute(pending.chat_id, pending.user_id)

        log.info(
            "капча провалена (%s), провал %s/%s, бан=%s: %s в %s",
            reason,
            strikes,
            self._config.ban_after_failures,
            banned,
            pending.user_id,
            pending.chat_id,
        )
        return banned

    async def _unmute(self, chat_id: int, user_id: int) -> bool:
        """Снять ограничение, не считая человека проверенным."""
        try:
            await self._bot.restrict_chat_member(
                chat_id=chat_id,
                user_id=user_id,
                permissions=await self._defaults.get(chat_id),
                use_independent_chat_permissions=True,
            )
            return True
        except TelegramAPIError as error:
            log.debug("не удалось снять мьют %s в %s: %s", user_id, chat_id, error)
            return False

    async def _mute(self, chat_id: int, user_id: int) -> bool:
        until = int(time.time()) + self._config.mute_fallback_seconds
        try:
            await self._bot.restrict_chat_member(
                chat_id=chat_id,
                user_id=user_id,
                permissions=MUTED,
                use_independent_chat_permissions=True,
                until_date=until,
            )
            return True
        except (TelegramBadRequest, TelegramForbiddenError) as error:
            log.warning("нет прав ограничить %s в %s: %s", user_id, chat_id, error)
            await self._notify_admins(
                f"Не могу ограничить участника <code>{user_id}</code> в чате"
                f" <code>{chat_id}</code>: {html.escape(str(error))}."
                " Нужны права администратора can_restrict_members."
            )
            return False

    async def _kick(self, chat_id: int, user_id: int) -> None:
        try:
            await self._bot.ban_chat_member(chat_id=chat_id, user_id=user_id)
            await self._bot.unban_chat_member(chat_id=chat_id, user_id=user_id, only_if_banned=True)
        except TelegramAPIError as error:
            log.warning("не удалось выгнать %s из %s: %s", user_id, chat_id, error)

    async def _ban(self, chat_id: int, user_id: int) -> None:
        try:
            await self._bot.ban_chat_member(chat_id=chat_id, user_id=user_id)
        except TelegramAPIError as error:
            log.warning("не удалось забанить %s в %s: %s", user_id, chat_id, error)

    async def _set_tag(self, chat_id: int, user_id: int, tag: str | None) -> None:
        if not self._config.unverified_tag:
            return
        try:
            await self._bot.set_chat_member_tag(chat_id=chat_id, user_id=user_id, tag=tag)
        except TelegramAPIError as error:
            log.debug("метка участника недоступна (%s): %s", chat_id, error)

    async def _send_challenge(self, chat_id: int, user: User, challenge: Challenge) -> None:
        minutes = max(1, self._config.captcha_timeout // 60)
        attempts = self._config.max_attempts
        limit = "Ответ принимается с одной попытки." if attempts == 1 else f"Попыток: {attempts}."
        text = (
            f"{mention(user)}, добро пожаловать. Чтобы писать в чате, ответьте на вопрос.\n\n"
            f"<b>{html.escape(challenge.question)}</b>\n\n"
            f"На ответ есть {minutes} мин. {limit}"
        )
        keyboard = _keyboard(chat_id, user.id, challenge)

        try:
            message = await self._bot.send_message(
                chat_id=chat_id, text=text, reply_markup=keyboard, receiver_user_id=user.id
            )
        except TelegramBadRequest as error:
            log.info("эфемерное сообщение недоступно (%s), обычное: %s", chat_id, error)
            message = await self._bot.send_message(chat_id=chat_id, text=text, reply_markup=keyboard)
            await self._storage.attach_message(chat_id, user.id, plain_message_id=message.message_id)
            return

        ephemeral_id = getattr(message, "ephemeral_message_id", None)
        if ephemeral_id is None:
            await self._storage.attach_message(chat_id, user.id, plain_message_id=message.message_id)
        else:
            await self._storage.attach_message(chat_id, user.id, ephemeral_message_id=ephemeral_id)

    async def _cleanup_message(self, pending: Pending) -> None:
        try:
            if pending.ephemeral_message_id is not None:
                await self._bot.delete_ephemeral_message(
                    chat_id=pending.chat_id,
                    receiver_user_id=pending.user_id,
                    ephemeral_message_id=pending.ephemeral_message_id,
                )
            elif pending.plain_message_id is not None:
                await self._bot.delete_message(
                    chat_id=pending.chat_id, message_id=pending.plain_message_id
                )
        except TelegramAPIError as error:
            log.debug("не удалось убрать сообщение капчи: %s", error)

    async def _notify_admins(self, text: str) -> None:
        if self._config.admin_log_chat_id is None:
            return
        try:
            await self._bot.send_message(chat_id=self._config.admin_log_chat_id, text=text)
        except TelegramAPIError as error:
            log.warning("не удалось уведомить админов: %s", error)
