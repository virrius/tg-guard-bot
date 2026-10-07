from aiogram import Router

from . import captcha, membership, moderation, panel, requests

router = Router(name="root")
# panel раньше moderation: тот перехватывает любое сообщение в группе.
router.include_router(panel.router)
router.include_router(membership.router)
router.include_router(requests.router)
router.include_router(captcha.router)
router.include_router(moderation.router)

__all__ = ["router"]
