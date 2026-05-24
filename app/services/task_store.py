from __future__ import annotations

import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

import aiosqlite

_db_path: Optional[Path] = None
_CREATE_TABLE = """
CREATE TABLE IF NOT EXISTS tasks (
    id TEXT PRIMARY KEY,
    filename TEXT NOT NULL,
    title TEXT,
    file_path TEXT NOT NULL,
    file_type TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    created_at TEXT NOT NULL,
    started_at TEXT,
    finished_at TEXT,
    error TEXT,
    output_md TEXT,
    output_media TEXT
);
"""

_CREATE_LOGS_TABLE = """
CREATE TABLE IF NOT EXISTS task_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id TEXT NOT NULL,
    timestamp TEXT NOT NULL,
    stage TEXT NOT NULL,
    message TEXT NOT NULL
);
"""

_CREATE_LOGS_INDEX = """
CREATE INDEX IF NOT EXISTS idx_task_logs_task_id ON task_logs(task_id);
"""


async def init_db(path: Path) -> None:
    global _db_path
    _db_path = path
    async with aiosqlite.connect(str(path)) as db:
        await db.execute(_CREATE_TABLE)
        await db.execute(_CREATE_LOGS_TABLE)
        await db.execute(_CREATE_LOGS_INDEX)
        await db.commit()


def _get_db_path() -> Path:
    assert _db_path is not None, "Database not initialized"
    return _db_path


async def create_task(
    filename: str, file_path: str, file_type: str, title: Optional[str] = None
) -> dict:
    task_id = uuid.uuid4().hex[:24]
    now = datetime.now(timezone.utc).isoformat()
    async with aiosqlite.connect(str(_get_db_path())) as db:
        await db.execute(
            "INSERT INTO tasks (id, filename, title, file_path, file_type, status, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (task_id, filename, title, file_path, file_type, "pending", now),
        )
        await db.commit()
    return {
        "task_id": task_id,
        "filename": filename,
        "title": title,
        "file_type": file_type,
        "status": "pending",
        "created_at": now,
    }


async def get_task(task_id: str) -> Optional[dict]:
    async with aiosqlite.connect(str(_get_db_path())) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)) as cur:
            row = await cur.fetchone()
            if row is None:
                return None
            return dict(row)


async def list_tasks(
    page: int = 1, page_size: int = 20, status_filter: Optional[str] = None
) -> tuple[int, list[dict]]:
    offset = (page - 1) * page_size
    async with aiosqlite.connect(str(_get_db_path())) as db:
        db.row_factory = aiosqlite.Row
        where = ""
        params: list = []
        if status_filter:
            where = "WHERE status = ?"
            params.append(status_filter)

        async with db.execute(
            f"SELECT COUNT(*) as cnt FROM tasks {where}", params
        ) as cur:
            row = await cur.fetchone()
            total = row["cnt"] if row else 0

        async with db.execute(
            f"SELECT * FROM tasks {where} ORDER BY created_at DESC LIMIT ? OFFSET ?",
            params + [page_size, offset],
        ) as cur:
            rows = [dict(r) for r in await cur.fetchall()]

    return total, rows


async def update_task(task_id: str, **kwargs) -> None:
    if not kwargs:
        return
    sets = ", ".join(f"{k} = ?" for k in kwargs)
    vals = list(kwargs.values()) + [task_id]
    async with aiosqlite.connect(str(_get_db_path())) as db:
        await db.execute(f"UPDATE tasks SET {sets} WHERE id = ?", vals)
        await db.commit()


async def update_task_cas(task_id: str, expected_status: str, **kwargs) -> bool:
    """CAS 更新：仅当当前 status == expected_status 时才执行更新，返回是否成功。"""
    if not kwargs:
        return False
    sets = ", ".join(f"{k} = ?" for k in kwargs)
    vals = list(kwargs.values()) + [task_id, expected_status]
    async with aiosqlite.connect(str(_get_db_path())) as db:
        cur = await db.execute(
            f"UPDATE tasks SET {sets} WHERE id = ? AND status = ?", vals
        )
        await db.commit()
        return cur.rowcount > 0


async def delete_task(task_id: str) -> bool:
    async with aiosqlite.connect(str(_get_db_path())) as db:
        cur = await db.execute("DELETE FROM tasks WHERE id = ?", (task_id,))
        await db.commit()
        return cur.rowcount > 0


async def get_stats() -> dict:
    async with aiosqlite.connect(str(_get_db_path())) as db:
        db.row_factory = aiosqlite.Row
        result = {"pending": 0, "processing": 0, "done": 0, "failed": 0, "cancelled": 0}
        async with db.execute(
            "SELECT status, COUNT(*) as cnt FROM tasks GROUP BY status"
        ) as cur:
            async for row in cur:
                s = row["status"]
                if s in result:
                    result[s] = row["cnt"]
        return result


async def get_pending_tasks() -> list[dict]:
    async with aiosqlite.connect(str(_get_db_path())) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute(
            "SELECT * FROM tasks WHERE status = 'pending' ORDER BY created_at ASC"
        ) as cur:
            return [dict(r) for r in await cur.fetchall()]


# ---- Task Logs ----


async def insert_task_log(
    task_id: str, timestamp: str, stage: str, message: str
) -> None:
    async with aiosqlite.connect(str(_get_db_path())) as db:
        await db.execute(
            "INSERT INTO task_logs (task_id, timestamp, stage, message) VALUES (?, ?, ?, ?)",
            (task_id, timestamp, stage, message),
        )
        await db.commit()


async def get_task_logs(task_id: str) -> list[dict]:
    async with aiosqlite.connect(str(_get_db_path())) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute(
            "SELECT timestamp, stage, message FROM task_logs WHERE task_id = ? ORDER BY id ASC",
            (task_id,),
        ) as cur:
            return [dict(r) for r in await cur.fetchall()]


async def delete_task_logs(task_id: str) -> None:
    async with aiosqlite.connect(str(_get_db_path())) as db:
        await db.execute("DELETE FROM task_logs WHERE task_id = ?", (task_id,))
        await db.commit()
