"""全局配置。

所有可变配置均通过环境变量注入（Docker 部署时由 install.sh 传入），
未设置时使用安全的默认值。数据目录用于存放 SQLite、上传文件、日志与密钥。
"""
from __future__ import annotations

import os
import secrets
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent


def _env_int(name: str, default: int) -> int:
    """读取整型环境变量，解析失败时回退默认值。"""
    try:
        return int(os.getenv(name, str(default)))
    except (TypeError, ValueError):
        return default


# ---------------------------------------------------------------------------
# 路径
# ---------------------------------------------------------------------------
DATA_DIR = Path(os.getenv("DATA_DIR", str(BASE_DIR / "data"))).resolve()
UPLOAD_DIR = DATA_DIR / "uploads"
LOG_DIR = DATA_DIR / "logs"
DB_PATH = Path(os.getenv("DB_PATH", str(DATA_DIR / "xtg.db"))).resolve()
SECRET_FILE = DATA_DIR / "app_secret.key"

# ---------------------------------------------------------------------------
# 管理员与安全
# ---------------------------------------------------------------------------
ADMIN_USERNAME = os.getenv("ADMIN_USERNAME", "admin").strip() or "admin"
ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD", "admin123")
SESSION_TTL_HOURS = _env_int("SESSION_TTL_HOURS", 72)
COOKIE_NAME = "xtg_session"
COOKIE_SECURE = os.getenv("COOKIE_SECURE", "0") == "1"

# ---------------------------------------------------------------------------
# 服务
# ---------------------------------------------------------------------------
INTERNAL_PORT = _env_int("INTERNAL_PORT", 8080)
# 公网访问地址，用于生成 Webhook 地址与通知里的“直达会话”链接，例如 https://bot.example.com
PUBLIC_BASE_URL = os.getenv("PUBLIC_BASE_URL", "").strip().rstrip("/")
TELEGRAM_API_BASE = os.getenv("TELEGRAM_API_BASE", "https://api.telegram.org").rstrip("/")

# 上传大小限制（网页端发送附件）
MAX_UPLOAD_MB = _env_int("MAX_UPLOAD_MB", 45)

# 日志级别：DEBUG 时输出调试日志，区分运行日志与调试日志
LOG_LEVEL = os.getenv("LOG_LEVEL", "INFO").upper()


def _resolve_app_secret() -> str:
    """获取应用签名密钥：优先环境变量，其次本地持久化文件，最后自动生成。"""
    env_secret = os.getenv("APP_SECRET", "").strip()
    if env_secret:
        return env_secret

    DATA_DIR.mkdir(parents=True, exist_ok=True)
    if SECRET_FILE.exists():
        value = SECRET_FILE.read_text(encoding="utf-8").strip()
        if value:
            return value

    value = secrets.token_urlsafe(48)
    SECRET_FILE.write_text(value, encoding="utf-8")
    try:
        SECRET_FILE.chmod(0o600)
    except OSError:
        pass
    return value


APP_SECRET = _resolve_app_secret()


def ensure_dirs() -> None:
    """确保运行所需目录存在（容器 volume 首次挂载时为空目录）。"""
    for path in (DATA_DIR, UPLOAD_DIR, LOG_DIR, DB_PATH.parent):
        path.mkdir(parents=True, exist_ok=True)
