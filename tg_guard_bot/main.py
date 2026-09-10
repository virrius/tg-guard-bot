from __future__ import annotations

import asyncio
import contextlib
import logging

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.exceptions import TelegramAPIError
from aiogram.types import (
    BotCommand,
    BotCommandScopeAllChatAdministrators,
    BotCommandScopeAllPrivateChats,
)

from .config import Config, load_config
from .gate import Gate
from .handlers import router
from .registry import Registry
from .storage import Storage

log = logging.getLogger(__name__)

SWEEP_INTERVAL = 5.0


async def _sweeper(gate: Gate) -> None:
    while True:
        await asyncio.sleep(SWEEP_INTERVAL)
        try:
            await gate.sweep()
        except Exception:  # noqa: BLE001 - фоновая задача не должна умирать
            log.exception("ошибка обхода просроченных капч")


async def _publish_commands(bot: Bot) -> None:
    try:
        await bot.set_my_commands(
            [BotCommand(command="chats", description="Группы под охраной")],
            scope=BotCommandScopeAllPrivateChats(),
        )
        await bot.set_my_commands(
            [BotCommand(command="guard", description="Охрана этой группы")],
            scope=BotCommandScopeAllChatAdministrators(),
        )
    except TelegramAPIError as error:
        log.warning("не удалось опубликовать команды бота: %s", error)


async def run(config: Config) -> None:
    bot = Bot(token=config.token, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    storage = Storage(config.db_path)
    await storage.open()

    dispatcher = Dispatcher()
    dispatcher.include_router(router)
    dispatcher["gate"] = Gate(bot, config, storage)
    dispatcher["registry"] = Registry(bot, storage)

    await _publish_commands(bot)

    forgotten = await dispatcher["gate"].forget_expired()
    if forgotten:
        log.info("карантинов снято без провала после простоя: %s", forgotten)

    sweeper = asyncio.create_task(_sweeper(dispatcher["gate"]))
    try:
        await dispatcher.start_polling(
            bot, allowed_updates=dispatcher.resolve_used_update_types()
        )
    finally:
        sweeper.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await sweeper
        await storage.close()
        await bot.session.close()


def main() -> None:
    config = load_config()
    logging.basicConfig(
        level=config.log_level,
        format="%(asctime)s %(levelname)-8s %(name)s: %(message)s",
    )
    asyncio.run(run(config))


if __name__ == "__main__":
    main()
