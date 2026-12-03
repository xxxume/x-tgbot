"""Telegram 更新处理：消息落库、文件落盘、WebDAV 同步、管理员通知。

只处理私聊消息（chat.type == "private"），忽略群组、频道及其他更新类型。
"""
from __future__ import annotations

import asyncio
import traceback
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .. import config
from ..database import add_log, serialize_conversation, utcnow, write_db
from ..logger import debug_logger, run_logger
from . import notifier, telegram, webdav
from .chat import (
    get_or_create_conversation,
    message_time,
    preview_for,
    sanitize_filename,
    save_incoming,
)


def _claim_update(bot_id: int, update_id: int) -> bool:
    """更新去重：Telegram 在超时重试时会重复推送同一 update。"""
    try:
        with write_db() as conn:
            cur = conn.execute(
                "INSERT OR IGNORE INTO processed_updates (bot_id, update_id, created_at)"
                " VALUES (?, ?, ?)",
                (bot_id, update_id, utcnow()),
            )
            return cur.rowcount == 1
    except Exception:
        run_logger.exception("更新去重失败，按新消息处理")
        return True


def _extract_content(message: dict[str, Any]) -> dict[str, Any]:
    """从 Telegram message 中提取文本 / 文件信息。"""
    caption = (message.get("caption") or "").strip()
    msg_id = message.get("message_id") or 0

    if message.get("text"):
        return {"msg_type": "text", "text": message["text"]}

    if message.get("photo"):
        photos = message["photo"]
        largest = max(photos, key=lambda p: p.get("file_size") or p.get("width") or 0)
        return {
            "msg_type": "photo",
            "text": caption,
            "file_id": largest.get("file_id", ""),
            "file_unique_id": largest.get("file_unique_id", ""),
            "file_size": largest.get("file_size") or 0,
            "file_name": f"photo_{msg_id}.jpg",
            "mime_type": "image/jpeg",
        }

    document = message.get("document")
    if document:
        name = document.get("file_name") or f"document_{msg_id}"
        return {
            "msg_type": "document",
            "text": caption,
            "file_id": document.get("file_id", ""),
            "file_unique_id": document.get("file_unique_id", ""),
            "file_size": document.get("file_size") or 0,
            "file_name": name,
            "mime_type": document.get("mime_type") or "application/octet-stream",
        }

    video = message.get("video")
    if video:
        return {
            "msg_type": "video",
            "text": caption,
            "file_id": video.get("file_id", ""),
            "file_unique_id": video.get("file_unique_id", ""),
            "file_size": video.get("file_size") or 0,
            "file_name": video.get("file_name") or f"video_{msg_id}.mp4",
            "mime_type": video.get("mime_type") or "video/mp4",
        }

    audio = message.get("audio")
    if audio:
        return {
            "msg_type": "audio",
            "text": caption,
            "file_id": audio.get("file_id", ""),
            "file_unique_id": audio.get("file_unique_id", ""),
            "file_size": audio.get("file_size") or 0,
            "file_name": audio.get("file_name") or f"audio_{msg_id}.mp3",
            "mime_type": audio.get("mime_type") or "audio/mpeg",
        }

    voice = message.get("voice")
    if voice:
        return {
            "msg_type": "voice",
            "text": caption,
            "file_id": voice.get("file_id", ""),
            "file_unique_id": voice.get("file_unique_id", ""),
            "file_size": voice.get("file_size") or 0,
            "file_name": f"voice_{msg_id}.ogg",
            "mime_type": voice.get("mime_type") or "audio/ogg",
        }

    animation = message.get("animation")
    if animation:
        return {
            "msg_type": "animation",
            "text": caption,
            "file_id": animation.get("file_id", ""),
            "file_unique_id": animation.get("file_unique_id", ""),
            "file_size": animation.get("file_size") or 0,
            "file_name": animation.get("file_name") or f"animation_{msg_id}.mp4",
            "mime_type": animation.get("mime_type") or "video/mp4",
        }

    sticker = message.get("sticker")
    if sticker:
        return {
            "msg_type": "sticker",
            "text": "",
            "file_id": sticker.get("file_id", ""),
            "file_unique_id": sticker.get("file_unique_id", ""),
            "file_size": sticker.get("file_size") or 0,
            "file_name": f"sticker_{msg_id}.webp",
            "mime_type": "image/webp",
        }

    # 其他类型（位置、联系人等）仅记录占位，保证后台可见
    return {"msg_type": "other", "text": "[暂不支持的消息类型]"}


def _update_webdav_status(message_id: int, status: str, remote_path: str = "") -> None:
    with write_db() as conn:
        conn.execute(
            "UPDATE messages SET webdav_status = ?, webdav_path = ? WHERE id = ?",
            (status, remote_path, message_id),
        )


async def _sync_webdav(
    bot: dict[str, Any],
    message_id: int,
    local_path: Path,
    remote_relative: str,
) -> None:
    """上传文件到 WebDAV，成功/失败均记录日志，不影响消息接收。"""
    config_dict = {
        "url": bot.get("webdav_url", ""),
        "username": bot.get("webdav_username", ""),
        "password": bot.get("webdav_password", ""),
        "remote_dir": bot.get("webdav_remote_dir", ""),
    }
    try:
        remote_url = await webdav.upload_file(config_dict, local_path, remote_relative)
        _update_webdav_status(message_id, "success", remote_url)
        add_log(
            bot["id"],
            "webdav",
            f"文件同步 WebDAV 成功: {local_path.name}",
            detail=remote_url,
        )
        run_logger.info("[WebDAV] Bot %s 上传成功: %s", bot["id"], remote_url)
    except Exception as exc:
        _update_webdav_status(message_id, "failed")
        add_log(
            bot["id"],
            "webdav",
            f"文件同步 WebDAV 失败: {local_path.name}",
            level="ERROR",
            detail=str(exc),
        )
        run_logger.error("[WebDAV] Bot %s 上传失败: %s", bot["id"], exc)


async def _store_file(
    bot: dict[str, Any],
    message_id: int,
    content: dict[str, Any],
) -> None:
    """下载用户文件到本地，并按需上传 WebDAV。"""
    bot_id = bot["id"]
    file_name = content.get("file_name") or "file"
    try:
        info = await telegram.get_file(bot["token"], content["file_id"])
        remote_file_path = info.get("file_path") or ""
        if not remote_file_path:
            raise telegram.TelegramError("Telegram 未返回文件路径")

        suffix = Path(remote_file_path).suffix
        safe_name = sanitize_filename(file_name)
        if not Path(safe_name).suffix and suffix:
            safe_name += suffix

        day = datetime.now(timezone.utc).strftime("%Y%m%d")
        relative = Path(str(bot_id)) / day / f"{uuid.uuid4().hex[:10]}_{safe_name}"
        dest = config.UPLOAD_DIR / relative
        image_size = await telegram.download_file(bot["token"], remote_file_path, dest)

        with write_db() as conn:
            conn.execute(
                "UPDATE messages"
                " SET local_path = ?, file_size = ?, file_name = ?,"
                "     mime_type = CASE WHEN mime_type = '' THEN ? ELSE mime_type END"
                " WHERE id = ?",
                (
                    relative.as_posix(),
                    image_size,
                    safe_name,
                    content.get("mime_type") or "",
                    message_id,
                ),
            )

        add_log(
            bot_id,
            "message",
            f"文件已保存到本地: {safe_name}",
            detail=f"{relative.as_posix()}（{image_size} 字节）",
        )

        if bot.get("webdav_enabled") and bot.get("webdav_url"):
            # 远端保留“日期 / 原始文件名”，msg_id 前缀避免同名覆盖
            remote_relative = f"{bot_id}/{day}/msg_{message_id}_{safe_name}"
            await _sync_webdav(bot, message_id, dest, remote_relative)
        else:
            _update_webdav_status(message_id, "skipped")

    except Exception as exc:
        _update_webdav_status(message_id, "failed")
        add_log(
            bot_id,
            "message",
            f"文件接收失败: {file_name}",
            level="ERROR",
            detail=str(exc),
        )
        run_logger.error("[文件] Bot %s 下载失败: %s", bot_id, exc)


async def process_update(bot: dict[str, Any], update: dict[str, Any]) -> None:
    """处理单条 Telegram update（Webhook 与 Long Polling 共用）。"""
    bot_id = bot["id"]
    try:
        update_id = update.get("update_id")
        if update_id is not None and not _claim_update(bot_id, int(update_id)):
            debug_logger.debug("[Bot %s] 重复 update %s，已忽略", bot_id, update_id)
            return

        message = update.get("message")
        if not isinstance(message, dict):
            return

        chat = message.get("chat") or {}
        if chat.get("type") != "private":
            debug_logger.debug(
                "[Bot %s] 忽略非私聊消息，chat.type=%s", bot_id, chat.get("type")
            )
            return

        sender = message.get("from") or {}
        if sender.get("is_bot"):
            return
        if not sender.get("id"):
            sender = {"id": chat.get("id"), "first_name": chat.get("first_name", "")}

        conversation, is_new = get_or_create_conversation(bot_id, sender)
        if conversation.get("is_blocked"):
            add_log(
                bot_id,
                "message",
                f"已拉黑用户 {sender.get('id')} 的消息被忽略",
                level="WARNING",
            )
            return

        content = _extract_content(message)
        created_at = message_time(message)
        saved = save_incoming(
            bot_id,
            conversation["id"],
            message.get("message_id"),
            content,
            created_at,
        )

        preview = preview_for(
            content["msg_type"], content.get("text", ""), content.get("file_name", "")
        )
        add_log(
            bot_id,
            "message",
            f"收到用户 {sender.get('id')} 的消息（{content['msg_type']}）",
            detail=preview,
        )
        run_logger.info(
            "[Bot %s] 收到私聊 %s（%s）: %s",
            bot_id,
            sender.get("id"),
            content["msg_type"],
            preview[:80],
        )

        # 文件下载 / WebDAV 备份放到后台任务，先保证消息入库与快速响应
        if content.get("file_id"):
            asyncio.create_task(_store_file(bot, saved["id"], content))

        # 管理员通知（含冷却合并策略）
        conversation_view = serialize_conversation(conversation)
        notifier.hub.schedule(bot, conversation_view, preview, is_new)

    except Exception:
        detail = traceback.format_exc()
        run_logger.exception("[Bot %s] 处理消息异常", bot_id)
        add_log(bot_id, "system", "处理消息异常", level="ERROR", detail=detail)
