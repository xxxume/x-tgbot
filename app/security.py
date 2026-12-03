"""单管理员鉴权。

- 账号密码来自环境变量（install.sh 交互式写入）；无注册入口。
- 登录成功后下发 HMAC 签名 Cookie，无需服务端会话存储，容器重启不失效。
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import time

from fastapi import Cookie, HTTPException

from . import config


def _sign(payload: str) -> str:
    return hmac.new(
        config.APP_SECRET.encode("utf-8"), payload.encode("utf-8"), hashlib.sha256
    ).hexdigest()


def create_session(username: str) -> str:
    """生成签名会话 token：base64(username|exp).signature"""
    expires = int(time.time()) + config.SESSION_TTL_HOURS * 3600
    payload = f"{username}|{expires}"
    # 去掉 base64 填充，避免 Cookie 值含 "=" 被部分客户端加引号
    encoded = (
        base64.urlsafe_b64encode(payload.encode("utf-8")).decode("utf-8").rstrip("=")
    )
    return f"{encoded}.{_sign(payload)}"


def verify_session(token: str | None) -> str | None:
    """校验会话 token，成功返回用户名。"""
    if not token:
        return None
    try:
        encoded, signature = token.split(".", 1)
        padded = encoded + "=" * (-len(encoded) % 4)
        payload = base64.urlsafe_b64decode(padded.encode("utf-8")).decode("utf-8")
        if not hmac.compare_digest(signature, _sign(payload)):
            return None
        username, expires = payload.rsplit("|", 1)
        if int(expires) < time.time():
            return None
        if not hmac.compare_digest(
            username.encode("utf-8"), config.ADMIN_USERNAME.encode("utf-8")
        ):
            return None
        return username
    except (ValueError, TypeError):
        return None


def check_credentials(username: str, password: str) -> bool:
    """常量时间比较；按 UTF-8 字节比较以支持中文账号/密码。"""
    ok_user = hmac.compare_digest(
        username.encode("utf-8"), config.ADMIN_USERNAME.encode("utf-8")
    )
    ok_pass = hmac.compare_digest(
        password.encode("utf-8"), config.ADMIN_PASSWORD.encode("utf-8")
    )
    return ok_user and ok_pass


def require_admin(xtg_session: str | None = Cookie(default=None)) -> str:
    """FastAPI 依赖：所有管理 API 必须登录。"""
    username = verify_session(xtg_session)
    if not username:
        raise HTTPException(status_code=401, detail="未登录或登录已过期")
    return username
