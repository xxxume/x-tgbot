"""Bot 管理：新增、编辑、删除、Webhook 设置、WebDAV / 通知测试。"""
from __future__ import annotations

import json
import secrets
import shutil
import sqlite3
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from .. import config
from ..database import add_log, db, get_bot, serialize_bot, utcnow, write_db
from ..security import require_admin
from ..services import notifier, telegram, webdav
from ..services.polling import polling_manager
from ..services.telegram import TelegramError

router = APIRouter(prefix="/api", dependencies=[Depends(require_admin)])


class BotCreate(BaseModel):
    name: str = ""
    token: str = ""
    public_base_url: str = ""


class BotUpdate(BaseModel):
    name: str | None = None
    token: str | None = None
    public_base_url: str | None = None
    polling_enabled: bool | None = None
    webdav_enabled: bool | None = None
    webdav_url: str | None = None
    webdav_username: str | None = None
    webdav_password: str | None = None
    webdav_remote_dir: str | None = None
    notify_enabled: bool | None = None
    notify_config: dict[str, Any] | None = None
    notify_mode: str | None = None
    notify_cooldown: int | None = None


class WebDAVTestPayload(BaseModel):
    url: str | None = None
    username: str | None = None
    password: str | None = None
    remote_dir: str | None = None


def _bot_or_404(bot_id: int) -> sqlite3.Row:
    bot = get_bot(bot_id)
    if bot is None:
        raise HTTPException(status_code=404, detail="Bot 不存在")
    return bot


async def _validate_token(token: str) -> dict[str, Any]:
    """调用 getMe 校验 Token 有效性。"""
    if not token:
        raise HTTPException(status_code=400, detail="请填写 Bot Token")
    try:
        return await telegram.get_me(token)
    except TelegramError as exc:
        raise HTTPException(status_code=400, detail=f"Bot Token 校验失败: {exc.message}")


@router.get("/bots")
async def list_bots() -> list[dict[str, Any]]:
    with db() as conn:
        rows = conn.execute(
            "SELECT b.*,"
            " (SELECT COALESCE(SUM(c.unread_count), 0) FROM conversations c"
            "  WHERE c.bot_id = b.id AND c.is_archived = 0) AS unread_total,"
            " (SELECT COUNT(*) FROM conversations c"
            "  WHERE c.bot_id = b.id AND c.is_archived = 0) AS conversation_count"
            " FROM bots b ORDER BY b.id ASC"
        ).fetchall()
    return [serialize_bot(row) for row in rows]


@router.post("/bots")
async def create_bot(payload: BotCreate) -> dict[str, Any]:
    token = payload.token.strip()
    me = await _validate_token(token)

    name = payload.name.strip() or f"@{me.get('username') or 'bot'}"
    base = payload.public_base_url.strip().rstrip("/")
    now = utcnow()
    secret = secrets.token_urlsafe(24)

    try:
        with write_db() as conn:
            cur = conn.execute(
                "INSERT INTO bots"
                " (name, token, tg_username, webhook_secret, public_base_url,"
                "  created_at, updated_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?)",
                (name, token, me.get("username", ""), secret, base, now, now),
            )
            bot_id = int(cur.lastrowid)
    except sqlite3.IntegrityError:
        raise HTTPException(status_code=400, detail="该 Bot Token 已存在")

    add_log(bot_id, "system", f"新增 Bot: {name} (@{me.get('username', '')})")
    return serialize_bot(get_bot(bot_id))


@router.put("/bots/{bot_id}")
async def update_bot(bot_id: int, payload: BotUpdate) -> dict[str, Any]:
    bot = _bot_or_404(bot_id)
    data = payload.model_dump(exclude_unset=True)
    if not data:
        return serialize_bot(bot)

    if "token" in data:
        token = (data["token"] or "").strip()
        if token != bot["token"]:
            me = await _validate_token(token)
            data["token"] = token
            data["tg_username"] = me.get("username", "")
    if "name" in data:
        data["name"] = (data["name"] or "").strip() or bot["name"]
    if "public_base_url" in data:
        data["public_base_url"] = (data["public_base_url"] or "").strip().rstrip("/")
    if "notify_config" in data:
        data["notify_config"] = json.dumps(
            data["notify_config"] or {}, ensure_ascii=False
        )
    if "notify_mode" in data:
        if data["notify_mode"] not in ("all", "first"):
            raise HTTPException(status_code=400, detail="通知模式不合法")
    if "notify_cooldown" in data:
        data["notify_cooldown"] = max(0, min(int(data["notify_cooldown"]), 86400))

    allowed = {
        "name",
        "token",
        "tg_username",
        "public_base_url",
        "polling_enabled",
        "webdav_enabled",
        "webdav_url",
        "webdav_username",
        "webdav_password",
        "webdav_remote_dir",
        "notify_enabled",
        "notify_config",
        "notify_mode",
        "notify_cooldown",
    }
    fields = {key: value for key, value in data.items() if key in allowed}
    if not fields:
        return serialize_bot(bot)

    fields["updated_at"] = utcnow()
    assignments = ", ".join(f"{key} = ?" for key in fields)
    values = [
        int(value) if isinstance(value, bool) else value for value in fields.values()
    ]
    with write_db() as conn:
        conn.execute(
            f"UPDATE bots SET {assignments} WHERE id = ?", (*values, bot_id)
        )

    updated = _bot_or_404(bot_id)

    # Polling 状态切换
    if updated["polling_enabled"]:
        if not bot["polling_enabled"]:
            # 开启轮询前先删除 Webhook（Telegram 不允许两者并存）
            try:
                await telegram.delete_webhook(updated["token"])
                with write_db() as conn:
                    conn.execute(
                        "UPDATE bots SET webhook_url = '' WHERE id = ?", (bot_id,)
                    )
            except TelegramError as exc:
                add_log(
                    bot_id,
                    "system",
                    "删除 Webhook 失败（继续启用轮询）",
                    level="WARNING",
                    detail=str(exc),
                )
        polling_manager.start(bot_id)
    else:
        polling_manager.stop(bot_id)

    add_log(bot_id, "system", "更新 Bot 配置")
    return serialize_bot(get_bot(bot_id))


@router.delete("/bots/{bot_id}")
async def delete_bot(bot_id: int) -> dict[str, Any]:
    bot = _bot_or_404(bot_id)
    polling_manager.stop(bot_id)

    try:
        await telegram.delete_webhook(bot["token"])
    except TelegramError:
        pass

    with write_db() as conn:
        conn.execute("DELETE FROM messages WHERE bot_id = ?", (bot_id,))
        conn.execute("DELETE FROM conversations WHERE bot_id = ?", (bot_id,))
        conn.execute("DELETE FROM processed_updates WHERE bot_id = ?", (bot_id,))
        conn.execute("DELETE FROM logs WHERE bot_id = ?", (bot_id,))
        conn.execute("DELETE FROM bots WHERE id = ?", (bot_id,))

    shutil.rmtree(config.UPLOAD_DIR / str(bot_id), ignore_errors=True)
    return {"ok": True}


@router.post("/bots/{bot_id}/webhook")
async def set_bot_webhook(bot_id: int) -> dict[str, Any]:
    bot = _bot_or_404(bot_id)
    base = (bot["public_base_url"] or config.PUBLIC_BASE_URL or "").rstrip("/")
    if not base:
        raise HTTPException(
            status_code=400,
            detail="请先填写公网访问地址（Bot 公网地址或环境变量 PUBLIC_BASE_URL）",
        )
    if not base.startswith("https://"):
        raise HTTPException(
            status_code=400,
            detail="Telegram 要求 Webhook 必须使用 HTTPS 地址，请配置反向代理与证书",
        )

    url = f"{base}/api/webhook/{bot_id}/{bot['webhook_secret']}"
    try:
        await telegram.set_webhook(bot["token"], url, bot["webhook_secret"])
    except TelegramError as exc:
        add_log(
            bot_id, "system", "设置 Webhook 失败", level="ERROR", detail=str(exc)
        )
        raise HTTPException(status_code=502, detail=f"设置 Webhook 失败: {exc.message}")

    polling_manager.stop(bot_id)
    with write_db() as conn:
        conn.execute(
            "UPDATE bots SET webhook_url = ?, polling_enabled = 0, updated_at = ?"
            " WHERE id = ?",
            (url, utcnow(), bot_id),
        )
    add_log(bot_id, "system", "Webhook 设置成功", detail=url)
    return {"ok": True, "url": url}


@router.delete("/bots/{bot_id}/webhook")
async def remove_bot_webhook(bot_id: int) -> dict[str, Any]:
    bot = _bot_or_404(bot_id)
    try:
        await telegram.delete_webhook(bot["token"])
    except TelegramError as exc:
        raise HTTPException(status_code=502, detail=f"删除 Webhook 失败: {exc.message}")

    with write_db() as conn:
        conn.execute(
            "UPDATE bots SET webhook_url = '', updated_at = ? WHERE id = ?",
            (utcnow(), bot_id),
        )
    add_log(bot_id, "system", "已删除 Webhook")
    return {"ok": True}


@router.get("/bots/{bot_id}/webhook")
async def get_bot_webhook(bot_id: int) -> dict[str, Any]:
    bot = _bot_or_404(bot_id)
    info: dict[str, Any] | None = None
    error = ""
    try:
        info = await telegram.get_webhook_info(bot["token"])
    except TelegramError as exc:
        error = exc.message
    view = serialize_bot(bot)
    return {
        "info": info,
        "error": error,
        "computed_webhook_url": view["computed_webhook_url"],
        "polling_enabled": bool(bot["polling_enabled"]),
    }


@router.post("/bots/{bot_id}/test-webdav")
async def test_webdav(bot_id: int, payload: WebDAVTestPayload) -> dict[str, Any]:
    bot = _bot_or_404(bot_id)
    cfg = {
        "url": payload.url if payload.url is not None else bot["webdav_url"],
        "username": (
            payload.username if payload.username is not None else bot["webdav_username"]
        ),
        "password": (
            payload.password if payload.password is not None else bot["webdav_password"]
        ),
        "remote_dir": (
            payload.remote_dir
            if payload.remote_dir is not None
            else bot["webdav_remote_dir"]
        ),
    }
    try:
        message = await webdav.test_connection(cfg)
    except Exception as exc:
        add_log(bot_id, "webdav", "WebDAV 连接测试失败", level="ERROR", detail=str(exc))
        raise HTTPException(status_code=400, detail=f"WebDAV 测试失败: {exc}")
    add_log(bot_id, "webdav", "WebDAV 连接测试成功")
    return {"ok": True, "message": message}


@router.post("/bots/{bot_id}/test-notify")
async def test_notify(bot_id: int) -> dict[str, Any]:
    bot = _bot_or_404(bot_id)
    results = await notifier.send_test(serialize_bot(bot))
    if not results:
        raise HTTPException(status_code=400, detail="请先启用至少一个通知渠道并保存配置")
    return {"ok": all(item["ok"] for item in results), "results": results}
