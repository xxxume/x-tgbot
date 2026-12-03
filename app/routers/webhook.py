"""Telegram Webhook 接收端。

Webhook 地址格式：/api/webhook/{bot_id}/{secret}
- secret 由系统随机生成，同时作为 Telegram secret_token 校验请求头。
- 收到更新后立即返回 200，消息处理放入后台任务，避免 Telegram 超时重试。
"""
from __future__ import annotations

import asyncio
import hmac

from fastapi import APIRouter, HTTPException, Request

from ..database import get_bot, serialize_bot
from ..logger import debug_logger, run_logger
from ..services.handler import process_update

router = APIRouter(prefix="/api")


@router.post("/webhook/{bot_id}/{secret}")
async def telegram_webhook(bot_id: int, secret: str, request: Request) -> dict:
    bot = get_bot(bot_id)
    if bot is None:
        raise HTTPException(status_code=404, detail="Bot 不存在")
    if not hmac.compare_digest(secret, bot["webhook_secret"]):
        raise HTTPException(status_code=403, detail="Webhook 密钥错误")

    header_secret = request.headers.get("X-Telegram-Bot-Api-Secret-Token")
    if header_secret and not hmac.compare_digest(header_secret, bot["webhook_secret"]):
        raise HTTPException(status_code=403, detail="Webhook 校验失败")

    try:
        update = await request.json()
    except ValueError:
        raise HTTPException(status_code=400, detail="无效的 JSON")

    if not isinstance(update, dict):
        raise HTTPException(status_code=400, detail="无效的更新内容")

    debug_logger.debug(
        "[Webhook] Bot %s 收到 update_id=%s", bot_id, update.get("update_id")
    )
    # 后台处理，先快速响应 Telegram
    task = asyncio.create_task(process_update(serialize_bot(bot), update))
    task.add_done_callback(
        lambda t: t.exception()
        and run_logger.error("[Webhook] Bot %s 后台处理异常: %s", bot_id, t.exception())
    )
    return {"ok": True}
