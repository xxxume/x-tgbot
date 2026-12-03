"""SQLite 数据层。

设计说明：
- 不引入 ORM，直接使用标准库 sqlite3，降低依赖与部署复杂度。
- 每次操作打开独立连接（WAL 模式），配合写锁避免并发写冲突。
- 所有时间使用 UTC ISO8601 字符串存储，前端按浏览器时区展示。
"""
from __future__ import annotations

import json
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any, Iterator

from . import config

# 写操作串行化，避免 SQLite "database is locked"
_write_lock = threading.Lock()

SCHEMA = """
CREATE TABLE IF NOT EXISTS bots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    token TEXT NOT NULL UNIQUE,
    tg_username TEXT NOT NULL DEFAULT '',
    webhook_secret TEXT NOT NULL,
    public_base_url TEXT NOT NULL DEFAULT '',
    webhook_url TEXT NOT NULL DEFAULT '',
    polling_enabled INTEGER NOT NULL DEFAULT 0,
    polling_offset INTEGER NOT NULL DEFAULT 0,
    webdav_enabled INTEGER NOT NULL DEFAULT 0,
    webdav_url TEXT NOT NULL DEFAULT '',
    webdav_username TEXT NOT NULL DEFAULT '',
    webdav_password TEXT NOT NULL DEFAULT '',
    webdav_remote_dir TEXT NOT NULL DEFAULT '',
    notify_enabled INTEGER NOT NULL DEFAULT 0,
    notify_config TEXT NOT NULL DEFAULT '{}',
    notify_mode TEXT NOT NULL DEFAULT 'all',
    notify_cooldown INTEGER NOT NULL DEFAULT 60,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS conversations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    bot_id INTEGER NOT NULL,
    tg_user_id INTEGER NOT NULL,
    username TEXT NOT NULL DEFAULT '',
    first_name TEXT NOT NULL DEFAULT '',
    last_name TEXT NOT NULL DEFAULT '',
    note TEXT NOT NULL DEFAULT '',
    is_archived INTEGER NOT NULL DEFAULT 0,
    is_blocked INTEGER NOT NULL DEFAULT 0,
    unread_count INTEGER NOT NULL DEFAULT 0,
    last_message_at TEXT NOT NULL DEFAULT '',
    last_message_preview TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    UNIQUE (bot_id, tg_user_id),
    FOREIGN KEY (bot_id) REFERENCES bots (id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    bot_id INTEGER NOT NULL,
    conversation_id INTEGER NOT NULL,
    tg_message_id INTEGER,
    direction TEXT NOT NULL,
    msg_type TEXT NOT NULL DEFAULT 'text',
    text TEXT NOT NULL DEFAULT '',
    file_id TEXT NOT NULL DEFAULT '',
    file_unique_id TEXT NOT NULL DEFAULT '',
    file_name TEXT NOT NULL DEFAULT '',
    file_size INTEGER NOT NULL DEFAULT 0,
    mime_type TEXT NOT NULL DEFAULT '',
    local_path TEXT NOT NULL DEFAULT '',
    webdav_status TEXT NOT NULL DEFAULT 'none',
    webdav_path TEXT NOT NULL DEFAULT '',
    is_read INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    FOREIGN KEY (conversation_id) REFERENCES conversations (id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS processed_updates (
    bot_id INTEGER NOT NULL,
    update_id INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (bot_id, update_id)
);

CREATE TABLE IF NOT EXISTS logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    bot_id INTEGER,
    category TEXT NOT NULL,
    level TEXT NOT NULL DEFAULT 'INFO',
    message TEXT NOT NULL,
    detail TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_conversations_bot
    ON conversations (bot_id, is_archived, last_message_at DESC);
CREATE INDEX IF NOT EXISTS idx_messages_conv
    ON messages (conversation_id, id);
CREATE INDEX IF NOT EXISTS idx_logs_created
    ON logs (created_at DESC);
CREATE INDEX IF NOT EXISTS idx_logs_bot_category
    ON logs (bot_id, category);
"""


def utcnow() -> str:
    """当前 UTC 时间（ISO8601，秒精度）。"""
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _connect() -> sqlite3.Connection:
    conn = sqlite3.connect(config.DB_PATH, timeout=20)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute("PRAGMA busy_timeout=20000")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


@contextmanager
def db() -> Iterator[sqlite3.Connection]:
    """只读/普通连接上下文。"""
    conn = _connect()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


@contextmanager
def write_db() -> Iterator[sqlite3.Connection]:
    """写操作连接上下文（全局串行）。"""
    with _write_lock:
        conn = _connect()
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()


def init_db() -> None:
    config.ensure_dirs()
    with write_db() as conn:
        conn.executescript(SCHEMA)


# ---------------------------------------------------------------------------
# 通用序列化 & 查询
# ---------------------------------------------------------------------------
def row_to_dict(row: sqlite3.Row | None) -> dict[str, Any] | None:
    if row is None:
        return None
    return {key: row[key] for key in row.keys()}


def serialize_bot(row: sqlite3.Row | dict) -> dict[str, Any]:
    """Bot 对外输出结构（含计算出的 Webhook 地址）。"""
    data = dict(row)
    try:
        data["notify_config"] = json.loads(data.get("notify_config") or "{}")
    except json.JSONDecodeError:
        data["notify_config"] = {}

    base = (data.get("public_base_url") or config.PUBLIC_BASE_URL or "").rstrip("/")
    if base:
        data["computed_webhook_url"] = (
            f"{base}/api/webhook/{data['id']}/{data['webhook_secret']}"
        )
    else:
        data["computed_webhook_url"] = ""
    return data


def serialize_conversation(row: sqlite3.Row | dict) -> dict[str, Any]:
    data = dict(row)
    first = (data.get("first_name") or "").strip()
    last = (data.get("last_name") or "").strip()
    full = f"{first} {last}".strip()
    username = (data.get("username") or "").strip()
    if full and username:
        display = f"{full} (@{username})"
    elif full:
        display = full
    elif username:
        display = f"@{username}"
    else:
        display = f"用户 {data.get('tg_user_id')}"
    data["display_name"] = display
    data["has_username"] = bool(username)
    return data


def serialize_message(row: sqlite3.Row | dict) -> dict[str, Any]:
    data = dict(row)
    data["has_file"] = bool(data.get("file_id") or data.get("local_path"))
    data["local_ready"] = bool(data.get("local_path"))
    return data


def get_bot(bot_id: int) -> sqlite3.Row | None:
    with db() as conn:
        return conn.execute("SELECT * FROM bots WHERE id = ?", (bot_id,)).fetchone()


def get_conversation(conv_id: int) -> sqlite3.Row | None:
    with db() as conn:
        return conn.execute(
            "SELECT * FROM conversations WHERE id = ?", (conv_id,)
        ).fetchone()


# ---------------------------------------------------------------------------
# 日志
# ---------------------------------------------------------------------------
def add_log(
    bot_id: int | None,
    category: str,
    message: str,
    level: str = "INFO",
    detail: str = "",
) -> None:
    """写入业务日志（类别：message / webdav / notify / api / system）。"""
    try:
        with write_db() as conn:
            conn.execute(
                "INSERT INTO logs (bot_id, category, level, message, detail, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?)",
                (bot_id, category, level, message, detail[:4000], utcnow()),
            )
    except Exception:  # 日志失败不能影响主流程
        pass


def list_logs(
    bot_id: int | None = None,
    category: str | None = None,
    level: str | None = None,
    limit: int = 100,
) -> list[dict[str, Any]]:
    sql = "SELECT * FROM logs WHERE 1=1"
    params: list[Any] = []
    if bot_id is not None:
        sql += " AND bot_id = ?"
        params.append(bot_id)
    if category:
        sql += " AND category = ?"
        params.append(category)
    if level:
        sql += " AND level = ?"
        params.append(level)
    sql += " ORDER BY id DESC LIMIT ?"
    params.append(max(1, min(limit, 500)))
    with db() as conn:
        return [dict(r) for r in conn.execute(sql, params).fetchall()]
