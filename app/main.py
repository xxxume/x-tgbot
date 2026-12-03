"""X-TG Bot 应用入口。

单容器部署：FastAPI 同时提供管理 API、Webhook 接收端与静态前端。
生产模式使用 Webhook；Long Polling 仅用于本地调试（可在 Bot 配置中开启）。
"""
from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from . import config, security
from .database import db, init_db, utcnow
from .logger import run_logger, setup_logging
from .routers import auth, bots, conversations, webhook
from .services import telegram
from .services.notifier import hub
from .services.polling import polling_manager

STATIC_DIR = Path(__file__).resolve().parent / "static"


@asynccontextmanager
async def lifespan(app: FastAPI):
    setup_logging()
    init_db()

    # 容器重启后恢复此前开启的 Long Polling 任务
    with db() as conn:
        rows = conn.execute(
            "SELECT id FROM bots WHERE polling_enabled = 1"
        ).fetchall()
    for row in rows:
        polling_manager.start(row["id"])

    run_logger.info(
        "X-TG Bot 启动完成，监听端口 %s，数据目录 %s",
        config.INTERNAL_PORT,
        config.DATA_DIR,
    )
    yield

    await polling_manager.stop_all()
    await hub.shutdown()
    await telegram.close_client()
    run_logger.info("X-TG Bot 已停止")


app = FastAPI(title="X-TG Bot", version="1.0.0", lifespan=lifespan, docs_url=None, redoc_url=None)

app.include_router(auth.router)
app.include_router(bots.router)
app.include_router(conversations.router)
app.include_router(webhook.router)

app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "same-origin")
    response.headers.setdefault(
        "Content-Security-Policy",
        "default-src 'self'; img-src 'self' data:; media-src 'self'; "
        "style-src 'self'; script-src 'self'; connect-src 'self'; "
        "font-src 'self'; frame-ancestors 'none'; base-uri 'none'; "
        "form-action 'self'",
    )
    return response


def _is_authenticated(request: Request) -> bool:
    return security.verify_session(request.cookies.get(config.COOKIE_NAME)) is not None


@app.get("/")
async def root() -> RedirectResponse:
    return RedirectResponse(url="/app")


@app.get("/login")
async def login_page(request: Request):
    if _is_authenticated(request):
        return RedirectResponse(url="/app")
    return FileResponse(STATIC_DIR / "login.html")


@app.get("/app")
async def app_page(request: Request):
    if not _is_authenticated(request):
        return RedirectResponse(url="/login")
    return FileResponse(STATIC_DIR / "app.html")


@app.get("/api/health")
async def health() -> dict:
    return {"status": "ok", "project": "X-TG Bot", "time": utcnow()}


@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception):
    run_logger.exception("未处理异常: %s %s", request.method, request.url.path)
    return JSONResponse(status_code=500, content={"detail": "服务器内部错误，请查看日志"})


if __name__ == "__main__":
    # 本地调试可直接 python -m app.main
    import uvicorn

    uvicorn.run("app.main:app", host="0.0.0.0", port=config.INTERNAL_PORT, reload=False)
