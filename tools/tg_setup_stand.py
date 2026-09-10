"""Собирает тестовый стенд: канал, группа обсуждений, бот в ней админом.

    .venv/Scripts/python tools/tg_setup_stand.py --bot vir_guard_test_bot

Работает от аккаунта, чьи доступы лежат в окружении (см. tools/_access.py). Печатает id
канала и группы в том виде, в котором их понимает Bot API.
"""

from __future__ import annotations

import argparse
import asyncio
from pathlib import Path

from telethon import TelegramClient, functions, types
from telethon.errors import RPCError
from telethon.sessions import StringSession

from _access import credentials


GUARD_RIGHTS = types.ChatAdminRights(
    change_info=False,
    post_messages=False,
    edit_messages=False,
    delete_messages=True,
    ban_users=True,
    invite_users=True,
    pin_messages=False,
    add_admins=False,
    anonymous=False,
    manage_call=False,
    other=True,
)


def _bot_api_id(entity) -> int:
    return int(f"-100{entity.id}")


async def _invite(client: TelegramClient, entity) -> str:
    exported = await client(
        functions.messages.ExportChatInviteRequest(peer=entity, request_needed=False)
    )
    return exported.link


async def run(args: argparse.Namespace) -> None:
    api_id, api_hash, session = credentials()
    client = TelegramClient(StringSession(session), api_id, api_hash)
    await client.start()

    if args.channel:
        channel = await client.get_entity(int(args.channel))
    else:
        channel = (
            await client(
                functions.channels.CreateChannelRequest(
                    title=args.title,
                    about="Стенд капча-гейта",
                    broadcast=True,
                    megagroup=False,
                )
            )
        ).chats[0]
    print(f"канал: {_bot_api_id(channel)} {channel.title}")

    if args.group:
        group = await client.get_entity(int(args.group))
    else:
        group = (
            await client(
                functions.channels.CreateChannelRequest(
                    title=f"{args.title} — обсуждение",
                    about="",
                    broadcast=False,
                    megagroup=True,
                )
            )
        ).chats[0]
    print(f"группа: {_bot_api_id(group)} {group.title}")

    # Привязка требует, чтобы история группы была открыта новым участникам.
    # Уже открытая история отвечает ChatNotModified — это не ошибка.
    try:
        await client(
            functions.channels.TogglePreHistoryHiddenRequest(channel=group, enabled=False)
        )
    except RPCError as error:
        print(f"история группы: {error}")
    try:
        await client(
            functions.channels.SetDiscussionGroupRequest(broadcast=channel, group=group)
        )
    except RPCError as error:
        print(f"привязка: {error}")
    else:
        print("группа привязана к каналу")

    bot = await client.get_entity(args.bot)
    try:
        await client(functions.channels.InviteToChannelRequest(channel=group, users=[bot]))
    except RPCError as error:
        print(f"бот уже в группе или добавить не удалось: {error}")
    await client(
        functions.channels.EditAdminRequest(
            channel=group, user_id=bot, admin_rights=GUARD_RIGHTS, rank="гейт"
        )
    )
    print(f"бот @{getattr(bot, 'username', args.bot)} — админ группы")

    post = await client.send_message(channel, "Тестовый пост. Комментарии открыты.")
    print(f"пост в канале: {post.id}")

    print(f"ссылка на канал: {await _invite(client, channel)}")
    print(f"ссылка на группу: {await _invite(client, group)}")

    print(
        "\nдальше:\n"
        f"  GUARDED_CHATS не нужен, группа сама попадёт в реестр\n"
        f"  прогон капчи: tools/e2e_captcha.py --chat {_bot_api_id(group)}"
    )
    await client.disconnect()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--bot", required=True, help="username тестового бота, без @")
    parser.add_argument("--title", default="Guard стенд")
    parser.add_argument("--channel", help="переиспользовать канал по id")
    parser.add_argument("--group", help="переиспользовать группу по id")
    asyncio.run(run(parser.parse_args()))


if __name__ == "__main__":
    main()
