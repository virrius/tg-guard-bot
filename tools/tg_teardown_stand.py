"""Удаляет стенд: канал и группу обсуждений. Удаление необратимо.

    .venv/Scripts/python tools/tg_teardown_stand.py -100123 -100456 --yes

Без --yes только печатает, что собирается снести. Работает от аккаунта, чьи
доступы лежат в окружении (см. tools/_access.py).
"""

from __future__ import annotations

import argparse
import asyncio
from pathlib import Path

from telethon import TelegramClient, functions
from telethon.errors import RPCError
from telethon.sessions import StringSession

from _access import credentials


async def run(args: argparse.Namespace) -> None:
    api_id, api_hash, session = credentials()
    client = TelegramClient(StringSession(session), api_id, api_hash)
    await client.start()

    for raw in args.chats:
        try:
            entity = await client.get_entity(int(raw))
        except (RPCError, ValueError) as error:
            print(f"{raw}: не нашёлся ({error})")
            continue

        title = getattr(entity, "title", str(raw))
        if not args.yes:
            print(f"{raw}: снёс бы «{title}»")
            continue

        try:
            await client(functions.channels.DeleteChannelRequest(channel=entity))
        except RPCError as error:
            print(f"{raw}: не удалилось ({error})")
        else:
            print(f"{raw}: «{title}» удалён")

    await client.disconnect()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("chats", nargs="+", help="id в форме Bot API, например -1001234567890")
    parser.add_argument("--yes", action="store_true", help="действительно удалить")
    asyncio.run(run(parser.parse_args()))


if __name__ == "__main__":
    main()
