from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone

from app.config import get_runtime_config
from app.services import task_store

logger = logging.getLogger(__name__)

_queue: asyncio.Queue | None = None
_workers: list[asyncio.Task] = []
_worker_id_counter: int = 0
# 正在处理的任务: task_id → asyncio.Task，用于支持硬取消
_running: dict[str, asyncio.Task] = {}
# 哨兵对象，放入队列让 worker 自行退出
_STOP = object()


async def start_workers() -> None:
    global _queue
    _queue = asyncio.Queue()

    # Load pending tasks from DB
    pending = await task_store.get_pending_tasks()
    for t in pending:
        await _queue.put(t["id"])
    logger.info("Loaded %d pending tasks into queue", len(pending))

    settings = get_runtime_config()
    _spawn_workers(settings.worker_concurrency)
    logger.info("启动了 %d 个 Worker", settings.worker_concurrency)


async def stop_workers() -> None:
    """优雅停止所有 worker，等待当前任务完成。"""
    if _queue is None:
        return
    alive = [w for w in _workers if not w.done()]
    for _ in alive:
        await _queue.put(_STOP)
    # 等待所有 worker 退出，给一个合理超时
    if alive:
        await asyncio.wait(alive, timeout=30)
    _workers.clear()
    logger.info("所有 Worker 已停止")


async def resize_workers() -> None:
    """根据当前配置动态调整 worker 数量。"""
    settings = get_runtime_config()
    target = settings.worker_concurrency
    current = len([w for w in _workers if not w.done()])

    if target > current:
        _spawn_workers(target - current)
        logger.info("Worker 扩容: %d → %d", current, target)
    elif target < current:
        # 放入 STOP 哨兵让多余 worker 退出
        for _ in range(current - target):
            await _queue.put(_STOP)
        logger.info("Worker 缩容: %d → %d", current, target)


def _spawn_workers(count: int) -> None:
    global _worker_id_counter
    # 清理已完成的 worker 引用，避免列表无限增长
    _workers[:] = [w for w in _workers if not w.done()]
    for _ in range(count):
        task = asyncio.create_task(_worker_loop(_worker_id_counter))
        _workers.append(task)
        _worker_id_counter += 1


async def enqueue(task_id: str) -> None:
    if _queue is not None:
        await _queue.put(task_id)


async def cancel_running(task_id: str) -> bool:
    """取消正在处理的任务，返回是否成功发送取消信号。"""
    t = _running.get(task_id)
    if t is not None and not t.done():
        t.cancel()
        logger.info("已向任务 %s 发送取消信号", task_id)
        return True
    return False


async def _worker_loop(worker_id: int) -> None:
    while True:
        item = await _queue.get()
        if item is _STOP:
            _queue.task_done()
            logger.info("Worker %d 收到停止信号，退出", worker_id)
            return
        task_id = item
        try:
            await _process(task_id, worker_id)
        except Exception as e:
            logger.exception("Worker %d failed on task %s: %s", worker_id, task_id, e)
        finally:
            _queue.task_done()


async def _process(task_id: str, worker_id: int) -> None:
    task = await task_store.get_task(task_id)
    if task is None or task["status"] not in ("pending",):
        return

    # CAS 守卫: 尝试将状态从 pending → processing，失败说明已被其他 worker 抢占
    now = datetime.now(timezone.utc).isoformat()
    updated = await task_store.update_task_cas(
        task_id, expected_status="pending", status="processing", started_at=now
    )
    if not updated:
        logger.debug("Worker %d: task %s 已被其他 worker 抢占，跳过", worker_id, task_id)
        return

    logger.info("Worker %d processing task %s (%s)", worker_id, task_id, task["filename"])

    from app.services.task_logger import emit, notify_task_done

    await emit(task_id, "system", "任务开始处理")

    # 用独立子 Task 运行 dispatch，以便外部可以 cancel 而不影响 worker loop
    from app.services.dispatcher import dispatch
    dispatch_task = asyncio.create_task(dispatch(task))
    _running[task_id] = dispatch_task

    try:
        await dispatch_task

        finished = datetime.now(timezone.utc).isoformat()
        await task_store.update_task(task_id, status="done", finished_at=finished)
        await emit(task_id, "system", "任务处理完成")
        notify_task_done(task_id)
        logger.info("Task %s completed", task_id)
    except asyncio.CancelledError:
        await emit(task_id, "system", "任务已被取消")
        notify_task_done(task_id)
        logger.info("Task %s 被取消，中断处理", task_id)
    except Exception as e:
        current = await task_store.get_task(task_id)
        if current and current["status"] == "cancelled":
            notify_task_done(task_id)
            return
        finished = datetime.now(timezone.utc).isoformat()
        await task_store.update_task(
            task_id, status="failed", finished_at=finished, error=str(e)
        )
        await emit(task_id, "system", f"任务失败: {e}")
        notify_task_done(task_id)
        logger.error("Task %s failed: %s", task_id, e)
    finally:
        _running.pop(task_id, None)
