"""登录 / 登出 / 当前用户。"""
from __future__ import annotations

import time

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel

from .. import config, security
from ..database import add_log

router = APIRouter(prefix="/api")

# 简单的登录失败保护：同一 IP 15 分钟内失败 10 次则临时锁定
_login_failures: dict[str, list[float]] = {}


class LoginPayload(BaseModel):
    username: str = ""
    password: str = ""


@router.post("/login")
async def login(payload: LoginPayload, request: Request, response: Response) -> dict:
    ip = request.client.host if request.client else "unknown"
    now = time.time()
    failures = [ts for ts in _login_failures.get(ip, []) if now - ts < 900]
    if len(failures) >= 10:
        raise HTTPException(status_code=429, detail="登录失败次数过多，请 15 分钟后再试")

    if not security.check_credentials(payload.username.strip(), payload.password):
        failures.append(now)
        _login_failures[ip] = failures
        add_log(None, "system", f"登录失败，来源 IP {ip}", level="WARNING")
        raise HTTPException(status_code=401, detail="用户名或密码错误")

    _login_failures.pop(ip, None)
    token = security.create_session(payload.username.strip())
    response.set_cookie(
        key=config.COOKIE_NAME,
        value=token,
        max_age=config.SESSION_TTL_HOURS * 3600,
        httponly=True,
        samesite="lax",
        secure=config.COOKIE_SECURE,
        path="/",
    )
    add_log(None, "system", f"管理员登录成功，来源 IP {ip}")
    return {"ok": True, "username": config.ADMIN_USERNAME}


@router.post("/logout")
async def logout(response: Response) -> dict:
    response.delete_cookie(config.COOKIE_NAME, path="/")
    return {"ok": True}


@router.get("/me")
async def me(username: str = Depends(security.require_admin)) -> dict:
    return {"username": username, "project": "X-TG Bot"}
