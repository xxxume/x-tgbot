"""日志系统。

日志分两类：
- 运行日志（run_logger）：消息接收、文件同步、通知推送等关键业务事件，默认 INFO 级别。
- 调试日志（debug_logger）：仅在 LOG_LEVEL=DEBUG 时输出，避免生产环境刷屏。

两类日志都会写入容器标准输出（docker logs 可见），同时运行日志会落盘到
$DATA_DIR/logs/app.log，方便排查问题。
"""
from __future__ import annotations

import logging
from logging.handlers import RotatingFileHandler

from . import config

_CONFIGURED = False


def setup_logging() -> None:
    """初始化日志（幂等）。"""
    global _CONFIGURED
    if _CONFIGURED:
        return
    _CONFIGURED = True

    config.ensure_dirs()

    fmt = logging.Formatter(
        "%(asctime)s [%(levelname)s] %(name)s: %(message)s", "%Y-%m-%d %H:%M:%S"
    )

    console = logging.StreamHandler()
    console.setFormatter(fmt)

    file_handler = RotatingFileHandler(
        config.LOG_DIR / "app.log",
        maxBytes=5 * 1024 * 1024,
        backupCount=3,
        encoding="utf-8",
    )
    file_handler.setFormatter(fmt)

    run_logger = logging.getLogger("xtg.run")
    run_logger.setLevel(getattr(logging, config.LOG_LEVEL, logging.INFO))
    run_logger.addHandler(console)
    run_logger.addHandler(file_handler)
    run_logger.propagate = False

    debug_logger = logging.getLogger("xtg.debug")
    debug_logger.setLevel(logging.DEBUG if config.LOG_LEVEL == "DEBUG" else logging.INFO)
    debug_logger.addHandler(console)
    debug_logger.propagate = False

    # 降低第三方库噪音
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("uvicorn.access").setLevel(logging.WARNING)


run_logger = logging.getLogger("xtg.run")
debug_logger = logging.getLogger("xtg.debug")
