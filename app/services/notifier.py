"""管理员多渠道通知。

支持：通用 Webhook（ntfy / 钉钉 / 飞书 / pushplus / 自定义）、SMTP 邮件、
Telegram 通知机器人、企业微信自建应用。

推送策略：
- notify_mode = all  ：全部消息推送
- notify_mode = first：仅新用户首条消息推送
- notify_cooldown    ：同一会话 N 秒内的多条消息合并为一条推送（0 表示不合并）
"""
from __future__ import annotations

import asyncio
import json
import smtplib
import time
from email.message import EmailMessage
from typing import Any, Awaitable, Callable

from .. import config
from ..database import add_log
from ..logger import debug_logger, run_logger
from . import telegram
from .telegram import get_client

# 企业微信 access_token 缓存：corp_id -> (token, expire_ts)
_wecom_tokens: dict[str, tuple[str, float]] = {}


# ---------------------------------------------------------------------------
# 通知文案
# ---------------------------------------------------------------------------
def _display_user(conv: dict[str, Any]) -> str:
    name = " ".join(
        part for part in (conv.get("first_name") or "", conv.get("last_name") or "") if part
    ).strip()
    username = (conv.get("username") or "").strip()
    label = name or (f"@{username}" if username else f"用户 {conv.get('tg_user_id')}")
    if name and username:
        label += f" (@{username})"
    return f"{label} [ID: {conv.get('tg_user_id')}]"


def build_notification_text(
    bot: dict[str, Any],
    conv: dict[str, Any],
    preview: str,
    count: int = 1,
) -> str:
    base = (bot.get("public_base_url") or config.PUBLIC_BASE_URL or "").rstrip("/")
    link = (
        f"{base}/app?bot={bot.get('id')}&conv={conv.get('id')}" if base else ""
    )
    content = preview
    if count > 1:
        content = f"[{count} 条新消息] 最新: {preview}"

    lines = [
        "【X-TG Bot 新消息】",
        f"机器人: {bot.get('name')}",
        f"用户: {_display_user(conv)}",
        f"内容: {content}",
    ]
    if conv.get("note"):
        lines.append(f"备注: {conv['note']}")
    if link:
        lines.append(f"直达会话: {link}")
    return "\n".join(lines)


def build_test_text(bot: dict[str, Any]) -> str:
    return (
        "【X-TG Bot 测试通知】\n"
        f"机器人: {bot.get('name')}\n"
        "这是一条测试消息，收到说明通知渠道配置正确。"
    )


# ---------------------------------------------------------------------------
# 渠道实现
# ---------------------------------------------------------------------------
def _check_api_result(resp: Any, success_codes: tuple[int, ...] = (0, 200)) -> None:
    """校验第三方接口的业务返回码（钉钉/飞书/企业微信/pushplus）。"""
    try:
        data = resp.json()
    except ValueError:
        return
    if not isinstance(data, dict):
        return
    code = data.get("errcode", data.get("code", data.get("StatusCode", 0)))
    if code not in success_codes:
        raise RuntimeError(f"接口返回错误: {data}")


def _ascii_header(value: str, fallback: str = "X-TG Bot") -> str:
    """HTTP 头必须是 ASCII，中文标题回退为项目名（完整标题已在正文中）。"""
    value = (value or "").strip()
    try:
        value.encode("ascii")
        return value or fallback
    except UnicodeEncodeError:
        return fallback


async def _send_webhook(cfg: dict[str, Any], title: str, text: str) -> None:
    webhook_type = (cfg.get("type") or "custom").lower()
    url = (cfg.get("url") or "").strip()
    if webhook_type == "pushplus" and not url:
        url = "https://www.pushplus.plus/send"
    if not url:
        raise ValueError("Webhook 地址为空")

    client = get_client()
    if webhook_type == "ntfy":
        # HTTP 头只允许 ASCII，中文标题放入正文，标题头使用 ASCII 兜底
        headers = {
            "Title": _ascii_header(title),
            "Tags": "telegram",
            "Priority": "default",
        }
        token = (cfg.get("token") or "").strip()
        if token:
            headers["Authorization"] = f"Bearer {token}"
        resp = await client.post(
            url, content=text.encode("utf-8"), headers=headers, timeout=20
        )
    elif webhook_type == "dingtalk":
        resp = await client.post(
            url,
            json={"msgtype": "text", "text": {"content": f"{title}\n{text}"}},
            timeout=20,
        )
    elif webhook_type == "feishu":
        resp = await client.post(
            url,
            json={"msg_type": "text", "content": {"text": f"{title}\n{text}"}},
            timeout=20,
        )
    elif webhook_type == "pushplus":
        token = (cfg.get("token") or "").strip()
        if not token:
            raise ValueError("pushplus 需要填写 token")
        resp = await client.post(
            url,
            json={
                "token": token,
                "title": title,
                "content": text.replace("\n", "<br>"),
                "template": "html",
            },
            timeout=20,
        )
    else:
        resp = await client.post(
            url,
            json={"title": title, "text": text, "content": text},
            timeout=20,
        )

    if resp.status_code >= 400:
        raise RuntimeError(f"HTTP {resp.status_code}: {resp.text[:200]}")
    if webhook_type != "ntfy":
        _check_api_result(resp)


def _send_smtp_sync(cfg: dict[str, Any], title: str, text: str) -> None:
    """SMTP 为阻塞 IO，放在线程池执行。"""
    host = (cfg.get("host") or "").strip()
    to_addr = (cfg.get("to") or "").strip()
    if not host or not to_addr:
        raise ValueError("SMTP 服务器或收件人未配置")

    port = int(cfg.get("port") or 465)
    username = (cfg.get("username") or "").strip()
    password = cfg.get("password") or ""
    from_addr = (cfg.get("from") or "").strip() or username
    use_ssl = bool(cfg.get("ssl", True))
    use_tls = bool(cfg.get("tls", True))

    msg = EmailMessage()
    msg["Subject"] = title
    msg["From"] = from_addr
    msg["To"] = to_addr
    msg.set_content(text)

    if use_ssl:
        server = smtplib.SMTP_SSL(host, port, timeout=25)
    else:
        server = smtplib.SMTP(host, port, timeout=25)
    try:
        if not use_ssl and use_tls:
            server.starttls()
        if username:
            server.login(username, password)
        server.send_message(msg)
    finally:
        try:
            server.quit()
        except Exception:
            pass


async def _send_smtp(cfg: dict[str, Any], title: str, text: str) -> None:
    await asyncio.to_thread(_send_smtp_sync, cfg, title, text)


async def _send_telegram(cfg: dict[str, Any], title: str, text: str) -> None:
    token = (cfg.get("token") or "").strip()
    chat_id = (cfg.get("chat_id") or "").strip()
    if not token or not chat_id:
        raise ValueError("Telegram 通知 Token 或 chat_id 未配置")
    await telegram.send_message(token, chat_id, f"{title}\n{text}")


async def _wecom_access_token(corp_id: str, corp_secret: str) -> str:
    now = time.time()
    cached = _wecom_tokens.get(corp_id)
    if cached and cached[1] > now + 60:
        return cached[0]

    resp = await get_client().get(
        "https://qyapi.weixin.qq.com/cgi-bin/gettoken",
        params={"corpid": corp_id, "corpsecret": corp_secret},
        timeout=20,
    )
    data = resp.json()
    if data.get("errcode") != 0:
        raise RuntimeError(f"获取企业微信 access_token 失败: {data}")
    token = data.get("access_token", "")
    expires_in = int(data.get("expires_in") or 7200)
    _wecom_tokens[corp_id] = (token, now + expires_in)
    return token


async def _send_wecom(cfg: dict[str, Any], title: str, text: str) -> None:
    corp_id = (cfg.get("corp_id") or "").strip()
    corp_secret = (cfg.get("corp_secret") or "").strip()
    agent_id = str(cfg.get("agent_id") or "").strip()
    if not corp_id or not corp_secret or not agent_id:
        raise ValueError("企业微信 corp_id / corp_secret / agent_id 未配置")

    token = await _wecom_access_token(corp_id, corp_secret)
    payload = {
        "touser": (cfg.get("to_user") or "@all").strip() or "@all",
        "msgtype": "text",
        "agentid": int(agent_id),
        "text": {"content": f"{title}\n{text}"},
    }
    resp = await get_client().post(
        "https://qyapi.weixin.qq.com/cgi-bin/message/send",
        params={"access_token": token},
        json=payload,
        timeout=20,
    )
    _check_api_result(resp)


CHANNELS: dict[str, tuple[str, Callable[[dict[str, Any], str, str], Awaitable[None]]]] = {
    "webhook": ("通用 Webhook", _send_webhook),
    "smtp": ("SMTP 邮件", _send_smtp),
    "telegram": ("Telegram", _send_telegram),
    "wecom": ("企业微信", _send_wecom),
}


def _parse_config(bot: dict[str, Any]) -> dict[str, Any]:
    cfg = bot.get("notify_config") or {}
    if isinstance(cfg, str):
        try:
            cfg = json.loads(cfg)
        except json.JSONDecodeError:
            cfg = {}
    return cfg if isinstance(cfg, dict) else {}


async def dispatch(bot: dict[str, Any], text: str, title: str) -> list[dict[str, Any]]:
    """向所有已启用的渠道推送，返回每个渠道的结果。"""
    cfg = _parse_config(bot)
    results: list[dict[str, Any]] = []

    for key, (label, sender) in CHANNELS.items():
        channel_cfg = cfg.get(key) or {}
        if not isinstance(channel_cfg, dict) or not channel_cfg.get("enabled"):
            continue
        try:
            await sender(channel_cfg, title, text)
            results.append({"channel": label, "ok": True, "error": ""})
            add_log(bot.get("id"), "notify", f"通知推送成功（{label}）")
            run_logger.info("[通知] Bot %s %s 推送成功", bot.get("id"), label)
        except Exception as exc:
            results.append({"channel": label, "ok": False, "error": str(exc)})
            add_log(
                bot.get("id"),
                "notify",
                f"通知推送失败（{label}）",
                level="ERROR",
                detail=str(exc),
            )
            run_logger.error("[通知] Bot %s %s 推送失败: %s", bot.get("id"), label, exc)

    if not results:
        debug_logger.debug("[通知] Bot %s 没有启用任何通知渠道", bot.get("id"))
    return results


async def send_test(bot: dict[str, Any]) -> list[dict[str, Any]]:
    """发送测试通知（忽略推送策略与冷却时间）。"""
    title = f"X-TG Bot - {bot.get('name')} 测试通知"
    return await dispatch(bot, build_test_text(bot), title)


class NotificationHub:
    """按会话合并通知的调度器。"""

    def __init__(self) -> None:
        self._pending: dict[int, dict[str, Any]] = {}
        self._tasks: dict[int, asyncio.Task] = {}

    def schedule(
        self,
        bot: dict[str, Any],
        conv: dict[str, Any],
        preview: str,
        is_new: bool,
    ) -> None:
        if not bot.get("notify_enabled"):
            return
        if (bot.get("notify_mode") or "all") == "first" and not is_new:
            return

        conv_id = int(conv["id"])
        pending = self._pending.get(conv_id)
        if pending is not None:
            pending["count"] += 1
            pending["preview"] = preview
            return

        cooldown = max(0, int(bot.get("notify_cooldown") or 0))
        self._pending[conv_id] = {
            "bot": dict(bot),
            "conv": dict(conv),
            "preview": preview,
            "count": 1,
        }
        if cooldown <= 0:
            asyncio.create_task(self._flush(conv_id))
        else:
            self._tasks[conv_id] = asyncio.create_task(
                self._delayed_flush(conv_id, cooldown)
            )

    async def _delayed_flush(self, conv_id: int, cooldown: int) -> None:
        try:
            await asyncio.sleep(cooldown)
        except asyncio.CancelledError:
            return
        await self._flush(conv_id)

    async def _flush(self, conv_id: int) -> None:
        item = self._pending.pop(conv_id, None)
        self._tasks.pop(conv_id, None)
        if not item:
            return

        bot = item["bot"]
        conv = item["conv"]
        text = build_notification_text(bot, conv, item["preview"], item["count"])
        title = f"X-TG Bot - {bot.get('name')} 新消息"
        try:
            await dispatch(bot, text, title)
        except Exception:
            run_logger.exception("[通知] Bot %s 推送异常", bot.get("id"))

    async def shutdown(self) -> None:
        for task in list(self._tasks.values()):
            task.cancel()
        self._tasks.clear()
        self._pending.clear()


hub = NotificationHub()
