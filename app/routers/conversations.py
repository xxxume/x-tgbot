"""会话、消息、文件下发与系统日志。"""
from __future__ import annotations

import mimetypes
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel

from .. import config
from ..database import (
    add_log,
    db,
    get_bot,
    get_conversation,
    list_logs,
    serialize_conversation,
    serialize_message,
    write_db,
)
from ..security import require_admin
from ..services import chat
from ..services.telegram import TelegramError

router = APIRouter(prefix="/api", dependencies=[Depends(require_admin)])

# 仅这些类型允许浏览器内联展示（图片预览/音视频），其余强制下载，
# 避免用户上传的 HTML / SVG 等在本站 origin 下执行脚本（存储型 XSS）
INLINE_SAFE_PREFIXES = (
    "image/jpeg",
    "image/png",
    "image/gif",
    "image/webp",
    "image/bmp",
    "video/",
    "audio/",
    # PDF / 纯文本可安全内联预览（配合 nosniff，避免 HTML 等脚本执行）
    "application/pdf",
    "text/plain",
    "text/csv",
)


class ConversationUpdate(BaseModel):
    note: str | None = None
    is_archived: bool | None = None
    is_blocked: bool | None = None


def _conv_or_404(conv_id: int) -> dict[str, Any]:
    row = get_conversation(conv_id)
    if row is None:
        raise HTTPException(status_code=404, detail="会话不存在")
    return dict(row)


@router.get("/bots/{bot_id}/conversations")
async def list_conversations(
    bot_id: int, archived: int = 0, q: str = ""
) -> list[dict[str, Any]]:
    if get_bot(bot_id) is None:
        raise HTTPException(status_code=404, detail="Bot 不存在")

    sql = "SELECT * FROM conversations WHERE bot_id = ? AND is_archived = ?"
    params: list[Any] = [bot_id, 1 if archived else 0]

    keyword = (q or "").strip()
    if keyword:
        like = f"%{keyword}%"
        sql += (
            " AND (username LIKE ? OR first_name LIKE ? OR last_name LIKE ?"
            " OR note LIKE ? OR CAST(tg_user_id AS TEXT) LIKE ?)"
        )
        params.extend([like, like, like, like, like])

    sql += " ORDER BY last_message_at DESC, id DESC LIMIT 500"
    with db() as conn:
        rows = conn.execute(sql, params).fetchall()
    return [serialize_conversation(row) for row in rows]


@router.get("/bots/{bot_id}/blocked")
async def list_blocked(bot_id: int) -> list[dict[str, Any]]:
    with db() as conn:
        rows = conn.execute(
            "SELECT * FROM conversations WHERE bot_id = ? AND is_blocked = 1"
            " ORDER BY last_message_at DESC, id DESC",
            (bot_id,),
        ).fetchall()
    return [serialize_conversation(row) for row in rows]


@router.get("/conversations/{conv_id}")
async def get_conversation_detail(conv_id: int) -> dict[str, Any]:
    return serialize_conversation(_conv_or_404(conv_id))


@router.get("/conversations/{conv_id}/messages")
async def list_messages(
    conv_id: int, limit: int = 60, before_id: int | None = None
) -> dict[str, Any]:
    _conv_or_404(conv_id)
    limit = max(1, min(limit, 200))

    sql = "SELECT * FROM messages WHERE conversation_id = ?"
    params: list[Any] = [conv_id]
    if before_id:
        sql += " AND id < ?"
        params.append(before_id)
    sql += " ORDER BY id DESC LIMIT ?"
    params.append(limit + 1)

    with db() as conn:
        rows = conn.execute(sql, params).fetchall()

    has_more = len(rows) > limit
    rows = rows[:limit]
    messages = [serialize_message(row) for row in reversed(rows)]
    return {"messages": messages, "has_more": has_more}


@router.post("/conversations/{conv_id}/read")
async def mark_read(conv_id: int) -> dict[str, Any]:
    _conv_or_404(conv_id)
    count = chat.mark_conversation_read(conv_id)
    return {"ok": True, "updated": count}


@router.put("/conversations/{conv_id}")
async def update_conversation(
    conv_id: int, payload: ConversationUpdate
) -> dict[str, Any]:
    conv = _conv_or_404(conv_id)
    fields: dict[str, Any] = {}

    if payload.note is not None:
        fields["note"] = payload.note.strip()[:500]
    if payload.is_archived is not None:
        fields["is_archived"] = int(payload.is_archived)
    if payload.is_blocked is not None:
        fields["is_blocked"] = int(payload.is_blocked)

    if not fields:
        return serialize_conversation(conv)

    assignments = ", ".join(f"{key} = ?" for key in fields)
    values = list(fields.values()) + [conv_id]
    with write_db() as conn:
        conn.execute(
            f"UPDATE conversations SET {assignments} WHERE id = ?", values
        )

    if "is_blocked" in fields:
        action = "拉黑" if fields["is_blocked"] else "解除拉黑"
        add_log(conv["bot_id"], "message", f"用户 {conv['tg_user_id']} 已{action}")
    if "is_archived" in fields:
        action = "归档" if fields["is_archived"] else "取消归档"
        add_log(conv["bot_id"], "message", f"会话 {conv_id} 已{action}")

    return serialize_conversation(get_conversation(conv_id))


@router.post("/conversations/{conv_id}/send")
async def send_message(
    conv_id: int,
    text: str = Form(""),
    file: UploadFile | None = File(None),
) -> dict[str, Any]:
    conv = _conv_or_404(conv_id)
    bot = get_bot(conv["bot_id"])
    if bot is None:
        raise HTTPException(status_code=404, detail="Bot 不存在")
    if conv["is_blocked"]:
        raise HTTPException(status_code=400, detail="该用户已被拉黑，无法发送消息")

    clean_text = (text or "").strip()
    if not clean_text and file is None:
        raise HTTPException(status_code=400, detail="请输入消息内容或选择文件")

    try:
        if file is not None:
            content = await file.read()
            if not content:
                raise HTTPException(status_code=400, detail="文件内容为空")
            max_bytes = config.MAX_UPLOAD_MB * 1024 * 1024
            if len(content) > max_bytes:
                raise HTTPException(
                    status_code=400,
                    detail=f"文件超过 {config.MAX_UPLOAD_MB}MB 限制",
                )
            mime_type = (
                file.content_type
                or mimetypes.guess_type(file.filename or "")[0]
                or "application/octet-stream"
            )
            message = await chat.send_file(
                bot,
                conv,
                file.filename or "file",
                content,
                mime_type,
                clean_text,
            )
            detail = f"文件 {file.filename}（{len(content)} 字节）"
        else:
            message = await chat.send_text(bot, conv, clean_text)
            detail = clean_text[:120]
    except TelegramError as exc:
        add_log(
            conv["bot_id"],
            "message",
            f"向用户 {conv['tg_user_id']} 发送消息失败",
            level="ERROR",
            detail=exc.message,
        )
        raise HTTPException(status_code=502, detail=f"发送失败: {exc.message}")

    add_log(
        conv["bot_id"],
        "message",
        f"网页端向用户 {conv['tg_user_id']} 发送消息",
        detail=detail,
    )
    return message


@router.get("/files/{message_id}")
async def download_file(message_id: int, inline: int = 0) -> FileResponse:
    with db() as conn:
        row = conn.execute(
            "SELECT * FROM messages WHERE id = ?", (message_id,)
        ).fetchone()
    if row is None or not row["local_path"]:
        raise HTTPException(status_code=404, detail="文件不存在或尚未下载完成")

    root = config.UPLOAD_DIR.resolve()
    path = (root / row["local_path"]).resolve()
    if not path.is_relative_to(root) or not path.is_file():
        raise HTTPException(status_code=404, detail="文件不存在")

    filename = row["file_name"] or path.name
    media_type = (
        row["mime_type"]
        or mimetypes.guess_type(filename)[0]
        or "application/octet-stream"
    )
    allow_inline = bool(inline) and media_type.startswith(INLINE_SAFE_PREFIXES)
    return FileResponse(
        path,
        media_type=media_type,
        filename=filename,
        content_disposition_type="inline" if allow_inline else "attachment",
    )


@router.get("/logs")
async def get_logs(
    bot_id: int | None = None,
    category: str = "",
    level: str = "",
    limit: int = 100,
) -> list[dict[str, Any]]:
    return list_logs(
        bot_id=bot_id,
        category=category or None,
        level=level or None,
        limit=limit,
    )
