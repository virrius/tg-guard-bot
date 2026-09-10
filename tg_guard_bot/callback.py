from __future__ import annotations

from aiogram.filters.callback_data import CallbackData


class CaptchaCB(CallbackData, prefix="cap"):
    chat_id: int
    user_id: int
    option: int


class PanelCB(CallbackData, prefix="pnl"):
    action: str
    chat_id: int
