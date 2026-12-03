"""Long Polling 模式（仅用于本地调试 / 无 HTTPS 环境）。

生产环境推荐 Webhook。启用 Polling 时需先删除 Webhook，两者不能同时使用。
"""
from __future__ import annotations

import asyncio

from ..database import add_log, get_bot, serialize_bot, write_db
from ..logger import debug_logger, run_logger
from . import telegram
from .handler import process_update
from .telegram import TelegramError


class PollingManager:
    def __init__(self) -> None:
        self._tasks: dict[int, asyncio.Task] = {}

    def is_running(self, bot_id: int) -> bool:
        task = self._tasks.get(bot_id)
        return bool(task and not task.done())

    def start(self, bot_id: int) -> None:
        self.stop(bot_id)
        self._tasks[bot_id] = asyncio.create_task(self._loop(bot_id))
        run_logger.info("[Polling] Bot %s 已启动 Long Polling", bot_id)
        add_log(bot_id, "system", "已启动 Long Polling 模式")

    def stop(self, bot_id: int) -> None:
        task = self._tasks.pop(bot_id, None)
        if task and not task.done():
            task.cancel()
            run_logger.info("[Polling] Bot %s 已停止 Long Polling", bot_id)

    async def stop_all(self) -> None:
        for bot_id in list(self._tasks.keys()):
            self.stop(bot_id)

    async def _save_offset(self, bot_id: int, offset: int) -> None:
        with write_db() as conn:
            conn.execute(
                "UPDATE bots SET polling_offset = ? WHERE id = ?", (offset, bot_id)
            )

    async def _loop(self, bot_id: int) -> None:
        offset = 0
        try:
            while True:
                row = get_bot(bot_id)
                if row is None or not row["polling_enabled"]:
                    break
                offset = int(row["polling_offset"] or offset)
                token = row["token"]

                try:
                    updates = await telegram.get_updates(token, offset, timeout=25)
                except asyncio.CancelledError:
                    raise
                except TelegramError as exc:
                    add_log(
                        bot_id,
                        "system",
                        "Long Polling 拉取更新失败",
                        level="ERROR",
                        detail=str(exc),
                    )
                    run_logger.error("[Polling] Bot %s 拉取失败: %s", bot_id, exc)
                    if exc.code in (401, 404):
                        with write_db() as conn:
                            conn.execute(
                                "UPDATE bots SET polling_enabled = 0 WHERE id = ?",
                                (bot_id,),
                            )
                        break
                    await asyncio.sleep(8)
                    continue
                except Exception as exc:
                    run_logger.error("[Polling] Bot %s 未知错误: %s", bot_id, exc)
                    await asyncio.sleep(5)
                    continue

                if updates:
                    for update in updates:
                        update_id = int(update.get("update_id") or 0)
                        offset = max(offset, update_id + 1)
                        await self._save_offset(bot_id, offset)
                        await process_update(serialize_bot(row), update)
                    debug_logger.debug(
                        "[Polling] Bot %s 处理 %s 条更新", bot_id, len(updates)
                    )
                else:
                    # 长轮询本身会阻塞，这里只做短暂让出，避免空转
                    await asyncio.sleep(0.5)
        except asyncio.CancelledError:
            run_logger.info("[Polling] Bot %s 任务被取消", bot_id)
            raise
        finally:
            self._tasks.pop(bot_id, None)


polling_manager = PollingManager()
