"""Telegram Bot API 客户端。

仅调用官方 HTTPS Bot API（含文件下载），不使用 Userbot / TDLib。
内置每个 Bot 独立的令牌桶限流，避免短时间高频调用触发 Telegram 429。
"""
from __future__ import annotations

import asyncio
import time
from pathlib import Path
from typing import Any

import httpx

from .. import config
from ..logger import debug_logger, run_logger


class TelegramError(Exception):
    """Bot API 调用异常。"""

    def __init__(
        self,
        message: str,
        code: int | None = None,
        retry_after: int | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.code = code
        self.retry_after = retry_after


class _RateLimiter:
    """令牌桶限流：默认每秒 25 次、突发 30 次（Telegram 私聊场景足够）。"""

    def __init__(self, rate: float = 25.0, burst: float = 30.0) -> None:
        self.rate = rate
        self.burst = burst
        self.tokens = burst
        self.updated = time.monotonic()
        self.lock = asyncio.Lock()

    async def acquire(self) -> None:
        async with self.lock:
            while True:
                now = time.monotonic()
                self.tokens = min(self.burst, self.tokens + (now - self.updated) * self.rate)
                self.updated = now
                if self.tokens >= 1:
                    self.tokens -= 1
                    return
                await asyncio.sleep((1 - self.tokens) / self.rate)


_limiters: dict[str, _RateLimiter] = {}
_client: httpx.AsyncClient | None = None


def _get_limiter(token: str) -> _RateLimiter:
    limiter = _limiters.get(token)
    if limiter is None:
        limiter = _RateLimiter()
        _limiters[token] = limiter
    return limiter


def get_client() -> httpx.AsyncClient:
    global _client
    if _client is None or _client.is_closed:
        _client = httpx.AsyncClient(
            timeout=httpx.Timeout(60.0, connect=10.0),
            follow_redirects=True,
        )
    return _client


async def close_client() -> None:
    global _client
    if _client is not None and not _client.is_closed:
        await _client.aclose()
    _client = None


def mask_token(token: str) -> str:
    """日志中隐藏 Token，避免泄露。"""
    if not token:
        return ""
    if len(token) <= 10:
        return "***"
    return f"{token[:6]}...{token[-4:]}"


async def call(
    token: str,
    method: str,
    params: dict[str, Any] | None = None,
    files: dict[str, Any] | None = None,
    timeout: float = 60.0,
    retries: int = 1,
) -> Any:
    """调用 Bot API 方法，返回 result 字段。

    对 429（retry_after）与 5xx 做一次退避重试；其余错误直接抛出。
    """
    if not token:
        raise TelegramError("Bot Token 未配置")

    url = f"{config.TELEGRAM_API_BASE}/bot{token}/{method}"
    limiter = _get_limiter(token)
    clean_params = {
        key: (str(value) if isinstance(value, (int, float, bool)) else value)
        for key, value in (params or {}).items()
        if value is not None
    }

    last_error: TelegramError | None = None
    for attempt in range(retries + 1):
        await limiter.acquire()
        try:
            resp = await get_client().post(
                url, data=clean_params, files=files, timeout=timeout
            )
        except httpx.HTTPError as exc:
            last_error = TelegramError(f"网络请求失败: {exc}")
            if attempt < retries:
                await asyncio.sleep(1.5)
                continue
            raise last_error from exc

        try:
            payload = resp.json()
        except ValueError:
            last_error = TelegramError(
                f"Bot API 返回非 JSON 响应（HTTP {resp.status_code}）",
                resp.status_code,
            )
            if resp.status_code >= 500 and attempt < retries:
                await asyncio.sleep(2)
                continue
            raise last_error

        if payload.get("ok"):
            debug_logger.debug("TG API %s 调用成功（%s）", method, mask_token(token))
            return payload.get("result")

        code = payload.get("error_code") or resp.status_code
        description = payload.get("description") or f"HTTP {resp.status_code}"
        retry_after = (payload.get("parameters") or {}).get("retry_after")
        last_error = TelegramError(description, code, retry_after)

        if code == 429 and attempt < retries:
            wait = int(retry_after or 3)
            run_logger.warning("TG API 限流 %s，%s 秒后重试", method, wait)
            await asyncio.sleep(wait)
            continue
        if code >= 500 and attempt < retries:
            await asyncio.sleep(2)
            continue
        raise last_error

    raise last_error or TelegramError("未知错误")


# ---------------------------------------------------------------------------
# 常用方法封装
# ---------------------------------------------------------------------------
async def get_me(token: str) -> dict[str, Any]:
    return await call(token, "getMe", timeout=20)


async def send_message(token: str, chat_id: int | str, text: str) -> dict[str, Any]:
    return await call(
        token,
        "sendMessage",
        {
            "chat_id": chat_id,
            "text": text,
            "disable_web_page_preview": True,
        },
    )


async def send_photo(
    token: str,
    chat_id: int | str,
    filename: str,
    content: bytes,
    mime_type: str,
    caption: str = "",
) -> dict[str, Any]:
    params: dict[str, Any] = {"chat_id": chat_id}
    if caption:
        params["caption"] = caption
    return await call(
        token,
        "sendPhoto",
        params,
        files={"photo": (filename, content, mime_type or "image/jpeg")},
    )


async def send_document(
    token: str,
    chat_id: int | str,
    filename: str,
    content: bytes,
    mime_type: str,
    caption: str = "",
) -> dict[str, Any]:
    params: dict[str, Any] = {"chat_id": chat_id}
    if caption:
        params["caption"] = caption
    return await call(
        token,
        "sendDocument",
        params,
        files={"document": (filename, content, mime_type or "application/octet-stream")},
    )


async def get_file(token: str, file_id: str) -> dict[str, Any]:
    return await call(token, "getFile", {"file_id": file_id}, timeout=30)


async def download_file(token: str, file_path: str, dest: Path) -> int:
    """下载 Telegram 文件到本地，返回字节数。"""
    url = f"{config.TELEGRAM_API_BASE}/file/bot{token}/{file_path}"
    dest.parent.mkdir(parents=True, exist_ok=True)
    written = 0
    async with get_client().stream("GET", url, timeout=120) as resp:
        if resp.status_code != 200:
            raise TelegramError(f"下载文件失败（HTTP {resp.status_code}）", resp.status_code)
        with open(dest, "wb") as fh:
            async for chunk in resp.aiter_bytes(1024 * 128):
                fh.write(chunk)
                written += len(chunk)
    return written


async def set_webhook(
    token: str, url: str, secret_token: str, drop_pending: bool = True
) -> bool:
    await call(
        token,
        "setWebhook",
        {
            "url": url,
            "secret_token": secret_token,
            "allowed_updates": '["message"]',
            "drop_pending_updates": drop_pending,
        },
        timeout=30,
    )
    return True


async def delete_webhook(token: str) -> bool:
    await call(token, "deleteWebhook", {"drop_pending_updates": False}, timeout=30)
    return True


async def get_webhook_info(token: str) -> dict[str, Any]:
    return await call(token, "getWebhookInfo", timeout=20)


async def get_updates(
    token: str, offset: int = 0, timeout: int = 25
) -> list[dict[str, Any]]:
    """Long Polling 拉取更新（仅调试模式使用）。"""
    result = await call(
        token,
        "getUpdates",
        {
            "offset": offset,
            "timeout": timeout,
            "allowed_updates": '["message"]',
        },
        timeout=timeout + 15,
    )
    return result or []
