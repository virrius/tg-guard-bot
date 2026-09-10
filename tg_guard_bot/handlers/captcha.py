from __future__ import annotations

from aiogram import Router
from aiogram.types import CallbackQuery

from ..callback import CaptchaCB
from ..gate import Gate

router = Router(name="captcha")


@router.callback_query(CaptchaCB.filter())
async def on_answer(query: CallbackQuery, callback_data: CaptchaCB, gate: Gate) -> None:
    if query.from_user.id != callback_data.user_id:
        await query.answer("Это не ваша проверка.", show_alert=True)
        return

    closed, text = await gate.on_answer(callback_data.chat_id, query.from_user, callback_data.option)
    await query.answer(text, show_alert=closed)
