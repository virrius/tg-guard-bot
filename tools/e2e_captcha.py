"""Живой прогон капчи тестовым аккаунтом — без участия человека.

    .venv/Scripts/python tools/e2e_captcha.py --chat -1001234567890 --answer correct

Аккаунт выходит из группы, заходит снова (это и есть событие, на которое встаёт
гейт), дожидается капчи, отвечает верно или неверно и проверяет исход. Правильный
вариант берётся из базы тестового бота, а не угадывается по тексту вопроса.
"""

from __future__ import annotations

import argparse
import asyncio
import sqlite3
import sys
import time
from pathlib import Path

from telethon import TelegramClient
from telethon.errors import RPCError
from telethon.sessions import StringSession
from telethon.tl.functions.channels import JoinChannelRequest, LeaveChannelRequest

from _access import credentials

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tg_guard_bot.callback import CaptchaCB  # noqa: E402

POLL_INTERVAL = 1.0


def _chat(raw: str) -> int | str:
    try:
        return int(raw)
    except ValueError:
        return raw


async def _pending_answer(db: Path, chat_id: int, user_id: int, timeout: float) -> int:
    """Ждём, пока бот запишет карантин, и читаем правильный вариант."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if db.is_file():
            with sqlite3.connect(f"file:{db}?mode=ro", uri=True) as conn:
                row = conn.execute(
                    "SELECT answer FROM pending WHERE chat_id = ? AND user_id = ?",
                    (chat_id, user_id),
                ).fetchone()
            if row is not None:
                return int(row[0])
        await asyncio.sleep(POLL_INTERVAL)
    raise SystemExit("бот не поставил карантин: капча не сработала")


async def _wait_for_captcha(client: TelegramClient, entity, timeout: float):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        async for message in client.iter_messages(entity, limit=10):
            if message.reply_markup is not None and message.buttons:
                return message
        await asyncio.sleep(POLL_INTERVAL)
    return None


async def _is_member(client: TelegramClient, entity) -> bool:
    try:
        await client.get_permissions(entity, await client.get_me())
    except RPCError:
        return False
    return True


async def run(args: argparse.Namespace) -> int:
    api_id, api_hash, session = credentials()
    client = TelegramClient(StringSession(session), api_id, api_hash)
    await client.start()

    me = await client.get_me()
    entity = await client.get_entity(_chat(args.chat))
    chat_id = int(f"-100{entity.id}")
    print(f"аккаунт {me.id}, чат {chat_id}")

    if await _is_member(client, entity):
        await client(LeaveChannelRequest(entity))
        print("вышли из группы")
        await asyncio.sleep(2)

    await client(JoinChannelRequest(entity))
    print("зашли в группу")

    answer = await _pending_answer(Path(args.db), chat_id, me.id, args.timeout)
    print(f"карантин поставлен, правильный вариант {answer}")

    captcha = await _wait_for_captcha(client, entity, args.timeout)
    if captcha is None:
        print("капчу аккаунт не видит — вероятно, она эфемерная и MTProto её не отдаёт")
    else:
        total = sum(len(row) for row in captcha.buttons)
        option = answer if args.answer == "correct" else (answer + 1) % total
        await captcha.click(
            data=CaptchaCB(chat_id=chat_id, user_id=me.id, option=option).pack().encode()
        )
        print(f"нажали вариант {option}")

    await asyncio.sleep(3)
    member = await _is_member(client, entity)
    probe_alive = False
    if member:
        probe = await client.send_message(entity, "проверка доступа")
        await asyncio.sleep(3)
        echo = await client.get_messages(entity, ids=probe.id)
        probe_alive = getattr(echo, "text", None) is not None

    print(f"итог: в группе={member}, сообщение прошло={probe_alive}")
    await client.disconnect()

    expected_member = args.answer == "correct"
    ok = member is expected_member and probe_alive is expected_member
    print("ОК" if ok else "НЕ СОШЛОСЬ")
    return 0 if ok else 1


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--chat", required=True, help="id или @username группы обсуждений")
    parser.add_argument("--answer", choices=("correct", "wrong"), default="correct")
    parser.add_argument("--db", default="data-test/guard.sqlite3", help="база тестового бота")
    parser.add_argument("--timeout", type=float, default=30.0)
    raise SystemExit(asyncio.run(run(parser.parse_args())))


if __name__ == "__main__":
    main()
