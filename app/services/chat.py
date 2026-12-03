"""会话与消息的共享数据操作。"""
from __future__ import annotations

import re
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .. import config
from ..database import serialize_message, utcnow, write_db
from . import telegram

_UNSAFE_NAME = re.compile(r'[\\/:*?"<>|\x00-\x1f]')


def sanitize_filename(name: str) -> str:
    """保留原始文件名，仅清理路径分隔符与控制字符。"""
    name = (name or "").replace("\\", "/").split("/")[-1]
    name = _UNSAFE_NAME.sub("_", name).strip(" .")
    if not name:
        name = "file"
    return name[:150]


def message_time(message: dict[str, Any]) -> str:
    """使用 Telegram 消息时间（UTC），缺失时取当前时间。"""
    timestamp = message.get("date")
    if isinstance(timestamp, (int, float)) and timestamp > 0:
        return datetime.fromtimestamp(timestamp, timezone.utc).isoformat(timespec="seconds")
    return utcnow()


def get_or_create_conversation(
    bot_id: int, user: dict[str, Any]
) -> tuple[dict[str, Any], bool]:
    """按 (bot_id, tg_user_id) 获取会话，不存在则创建。返回 (会话, 是否新建)。"""
    tg_user_id = int(user.get("id"))
    username = (user.get("username") or "").strip()
    first_name = (user.get("first_name") or "").strip()
    last_name = (user.get("last_name") or "").strip()

    with write_db() as conn:
        row = conn.execute(
            "SELECT * FROM conversations WHERE bot_id = ? AND tg_user_id = ?",
            (bot_id, tg_user_id),
        ).fetchone()
        is_new = row is None

        if is_new:
            now = utcnow()
            cur = conn.execute(
                "INSERT INTO conversations"
                " (bot_id, tg_user_id, username, first_name, last_name, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?)",
                (bot_id, tg_user_id, username, first_name, last_name, now),
            )
            row = conn.execute(
                "SELECT * FROM conversations WHERE id = ?", (cur.lastrowid,)
            ).fetchone()
        else:
            # 用户资料可能变化，实时更新；Telegram 未返回的字段保留旧值
            conn.execute(
                "UPDATE conversations SET username = ?, first_name = ?, last_name = ?"
                " WHERE id = ?",
                (
                    username or row["username"],
                    first_name or row["first_name"],
                    last_name or row["last_name"],
                    row["id"],
                ),
            )
            row = conn.execute(
                "SELECT * FROM conversations WHERE id = ?", (row["id"],)
            ).fetchone()

    return dict(row), is_new


def preview_for(msg_type: str, text: str, file_name: str) -> str:
    """生成会话列表中的摘要文本。"""
    text = (text or "").strip().replace("\n", " ")
    if text:
        return text[:120]
    mapping = {
        "photo": "[图片]",
        "video": "[视频]",
        "audio": "[音频]",
        "voice": "[语音]",
        "document": f"[文件] {file_name}" if file_name else "[文件]",
        "sticker": "[贴纸]",
        "animation": "[动图]",
    }
    return mapping.get(msg_type, "[消息]")


def save_incoming(
    bot_id: int,
    conversation_id: int,
    tg_message_id: int | None,
    content: dict[str, Any],
    created_at: str,
) -> dict[str, Any]:
    """保存用户发来的消息，并更新会话未读数与摘要。"""
    preview = preview_for(
        content["msg_type"], content.get("text", ""), content.get("file_name", "")
    )
    with write_db() as conn:
        cur = conn.execute(
            "INSERT INTO messages"
            " (bot_id, conversation_id, tg_message_id, direction, msg_type, text,"
            "  file_id, file_unique_id, file_name, file_size, mime_type,"
            "  webdav_status, is_read, created_at)"
            " VALUES (?, ?, ?, 'in', ?, ?, ?, ?, ?, ?, ?, ?, 0, ?)",
            (
                bot_id,
                conversation_id,
                tg_message_id,
                content["msg_type"],
                content.get("text", ""),
                content.get("file_id", ""),
                content.get("file_unique_id", ""),
                content.get("file_name", ""),
                int(content.get("file_size") or 0),
                content.get("mime_type", ""),
                "pending" if content.get("file_id") else "none",
                created_at,
            ),
        )
        conn.execute(
            "UPDATE conversations"
            " SET last_message_at = ?, last_message_preview = ?,"
            "     unread_count = unread_count + 1"
            " WHERE id = ?",
            (created_at, preview, conversation_id),
        )
        row = conn.execute(
            "SELECT * FROM messages WHERE id = ?", (cur.lastrowid,)
        ).fetchone()
    return serialize_message(row)


def save_outgoing(
    bot_id: int,
    conversation_id: int,
    tg_message_id: int | None,
    msg_type: str,
    text: str,
    file_name: str = "",
    file_size: int = 0,
    mime_type: str = "",
    local_path: str = "",
) -> dict[str, Any]:
    """保存网页端发出的消息。"""
    now = utcnow()
    preview = preview_for(msg_type, text, file_name)
    with write_db() as conn:
        cur = conn.execute(
            "INSERT INTO messages"
            " (bot_id, conversation_id, tg_message_id, direction, msg_type, text,"
            "  file_name, file_size, mime_type, local_path, is_read, created_at)"
            " VALUES (?, ?, ?, 'out', ?, ?, ?, ?, ?, ?, 1, ?)",
            (
                bot_id,
                conversation_id,
                tg_message_id,
                msg_type,
                text,
                file_name,
                file_size,
                mime_type,
                local_path,
                now,
            ),
        )
        conn.execute(
            "UPDATE conversations"
            " SET last_message_at = ?, last_message_preview = ? WHERE id = ?",
            (now, preview, conversation_id),
        )
        row = conn.execute(
            "SELECT * FROM messages WHERE id = ?", (cur.lastrowid,)
        ).fetchone()
    return serialize_message(row)


async def send_text(
    bot: dict[str, Any], conversation: dict[str, Any], text: str
) -> dict[str, Any]:
    """网页端发送文本消息。"""
    result = await telegram.send_message(
        bot["token"], conversation["tg_user_id"], text
    )
    return save_outgoing(
        bot["id"],
        conversation["id"],
        result.get("message_id"),
        "text",
        text,
    )


async def send_file(
    bot: dict[str, Any],
    conversation: dict[str, Any],
    filename: str,
    content: bytes,
    mime_type: str,
    caption: str = "",
) -> dict[str, Any]:
    """网页端发送图片 / 附件。"""
    safe_name = sanitize_filename(filename)
    image_types = {"image/jpeg", "image/png", "image/webp"}
    is_image = (mime_type or "").lower() in image_types

    if is_image:
        result = await telegram.send_photo(
            bot["token"],
            conversation["tg_user_id"],
            safe_name,
            content,
            mime_type,
            caption,
        )
        msg_type = "photo"
    else:
        result = await telegram.send_document(
            bot["token"],
            conversation["tg_user_id"],
            safe_name,
            content,
            mime_type,
            caption,
        )
        msg_type = "document"

    # 网页端发出的文件同样落盘一份，便于后台再次下载/预览
    rel_path = ""
    try:
        day = datetime.now(timezone.utc).strftime("%Y%m%d")
        relative = Path(str(bot["id"])) / "outbox" / day / f"{uuid.uuid4().hex[:10]}_{safe_name}"
        dest = config.UPLOAD_DIR / relative
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(content)
        rel_path = relative.as_posix()
    except OSError:
        rel_path = ""

    return save_outgoing(
        bot["id"],
        conversation["id"],
        result.get("message_id"),
        msg_type,
        caption,
        file_name=safe_name,
        file_size=len(content),
        mime_type=mime_type,
        local_path=rel_path,
    )


def mark_conversation_read(conversation_id: int) -> int:
    """标记会话内所有用户消息为已读，并清零未读数。"""
    with write_db() as conn:
        cur = conn.execute(
            "UPDATE messages SET is_read = 1"
            " WHERE conversation_id = ? AND direction = 'in' AND is_read = 0",
            (conversation_id,),
        )
        conn.execute(
            "UPDATE conversations SET unread_count = 0 WHERE id = ?",
            (conversation_id,),
        )
    return cur.rowcount
