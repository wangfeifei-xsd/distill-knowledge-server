from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from fastapi.responses import StreamingResponse

from app.config import get_settings
from app.models.schemas import (
    StatsResponse,
    TaskListResponse,
    TaskResponse,
    TaskStatus,
)
from app.services import task_store
from app.services.task_queue import enqueue

router = APIRouter(prefix="/api/v1", tags=["tasks"])

ALLOWED_EXTENSIONS = {
    ".pdf", ".docx", ".xlsx",
    ".png", ".jpg", ".jpeg", ".gif", ".webp",
    ".mp4", ".webm", ".mov",
}

FILE_TYPE_MAP = {
    ".pdf": "pdf",
    ".docx": "docx",
    ".xlsx": "xlsx",
    ".png": "image", ".jpg": "image", ".jpeg": "image",
    ".gif": "image", ".webp": "image",
    ".mp4": "video", ".webm": "video", ".mov": "video",
}


@router.post("/tasks", response_model=TaskResponse, status_code=201)
async def create_task(
    file: UploadFile = File(...),
    title: Optional[str] = Form(None),
):
    filename = (file.filename or "upload.bin").strip()
    ext = Path(filename).suffix.lower()
    if ext not in ALLOWED_EXTENSIONS:
        raise HTTPException(
            status_code=400,
            detail=f"不支持的文件类型: {ext}，允许: {', '.join(sorted(ALLOWED_EXTENSIONS))}",
        )

    file_type = FILE_TYPE_MAP.get(ext, "unknown")
    settings = get_settings()

    # Create task record first to get ID
    task = await task_store.create_task(
        filename=filename,
        file_path="",  # will update after saving
        file_type=file_type,
        title=title,
    )
    task_id = task["task_id"]

    # Save uploaded file
    upload_dir = settings.data_dir / "uploads" / task_id
    upload_dir.mkdir(parents=True, exist_ok=True)
    file_path = upload_dir / filename

    content = await file.read()
    file_path.write_bytes(content)

    # Update file_path in DB
    await task_store.update_task(task_id, file_path=str(file_path))

    # Enqueue for processing
    await enqueue(task_id)

    return TaskResponse(
        task_id=task_id,
        filename=filename,
        title=title,
        file_type=file_type,
        status=TaskStatus.pending,
        created_at=task["created_at"],
    )


@router.get("/tasks", response_model=TaskListResponse)
async def list_tasks(
    page: int = 1,
    page_size: int = 20,
    status: Optional[str] = None,
):
    total, rows = await task_store.list_tasks(page, page_size, status)
    items = [
        TaskResponse(
            task_id=r["id"],
            filename=r["filename"],
            title=r.get("title"),
            file_type=r["file_type"],
            status=TaskStatus(r["status"]),
            created_at=r["created_at"],
            started_at=r.get("started_at"),
            finished_at=r.get("finished_at"),
            error=r.get("error"),
        )
        for r in rows
    ]
    return TaskListResponse(total=total, items=items)


@router.get("/tasks/{task_id}", response_model=TaskResponse)
async def get_task(task_id: str):
    row = await task_store.get_task(task_id)
    if row is None:
        raise HTTPException(status_code=404, detail="任务不存在")

    output_info = None
    if row["status"] == "done" and row.get("output_md"):
        output_info = _build_output_info(row)

    return TaskResponse(
        task_id=row["id"],
        filename=row["filename"],
        title=row.get("title"),
        file_type=row["file_type"],
        status=TaskStatus(row["status"]),
        created_at=row["created_at"],
        started_at=row.get("started_at"),
        finished_at=row.get("finished_at"),
        error=row.get("error"),
        output=output_info,
    )


@router.delete("/tasks/{task_id}")
async def delete_task(task_id: str):
    row = await task_store.get_task(task_id)
    if row is None:
        raise HTTPException(status_code=404, detail="任务不存在")

    settings = get_settings()
    # Clean up files
    upload_dir = settings.data_dir / "uploads" / task_id
    output_dir = settings.data_dir / "output" / task_id
    if upload_dir.exists():
        shutil.rmtree(upload_dir)
    if output_dir.exists():
        shutil.rmtree(output_dir)

    await task_store.delete_task(task_id)
    await task_store.delete_task_logs(task_id)
    return {"message": "已删除"}


@router.post("/tasks/{task_id}/retry")
async def retry_task(task_id: str):
    row = await task_store.get_task(task_id)
    if row is None:
        raise HTTPException(status_code=404, detail="任务不存在")
    if row["status"] != "failed":
        raise HTTPException(status_code=400, detail="只能重试失败的任务")

    await task_store.update_task(
        task_id, status="pending", started_at=None, finished_at=None, error=None
    )
    await enqueue(task_id)
    return {"message": "已重新入队"}


@router.post("/tasks/{task_id}/cancel")
async def cancel_task(task_id: str):
    row = await task_store.get_task(task_id)
    if row is None:
        raise HTTPException(status_code=404, detail="任务不存在")
    if row["status"] not in ("pending", "processing"):
        raise HTTPException(status_code=400, detail="只能取消排队中或处理中的任务")

    await task_store.update_task(task_id, status="cancelled")

    # 如果正在处理，发送取消信号中断协程
    if row["status"] == "processing":
        from app.services.task_queue import cancel_running
        await cancel_running(task_id)

    return {"message": "已取消"}


@router.get("/stats", response_model=StatsResponse)
async def get_stats():
    stats = await task_store.get_stats()
    return StatsResponse(**stats)


@router.get("/tasks/{task_id}/logs")
async def get_task_logs(task_id: str):
    """获取任务的历史执行日志。"""
    row = await task_store.get_task(task_id)
    if row is None:
        raise HTTPException(status_code=404, detail="任务不存在")
    logs = await task_store.get_task_logs(task_id)
    return logs


@router.get("/tasks/{task_id}/logs/stream")
async def stream_task_logs(task_id: str):
    """SSE 端点，实时推送任务执行日志。"""
    row = await task_store.get_task(task_id)
    if row is None:
        raise HTTPException(status_code=404, detail="任务不存在")

    from app.services.task_logger import subscribe

    async def event_generator():
        async for event in subscribe(task_id):
            data = json.dumps(event, ensure_ascii=False)
            yield f"event: log\ndata: {data}\n\n"
        # Task finished
        yield "event: done\ndata: {}\n\n"

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


def _build_output_info(row: dict):
    """从任务记录构建 output 摘要信息。"""
    from app.models.schemas import TaskOutputInfo
    import json
    import zipfile

    md_path = Path(row["output_md"]) if row.get("output_md") else None
    media_path = Path(row["output_media"]) if row.get("output_media") else None

    md_preview = None
    if md_path and md_path.is_file():
        text = md_path.read_text(encoding="utf-8")
        md_preview = text[:500]  # 前 500 字符作为预览

    media_count = 0
    if media_path and media_path.is_file():
        try:
            with zipfile.ZipFile(media_path, "r") as zf:
                if "pathy_media_export.json" in zf.namelist():
                    export_data = json.loads(zf.read("pathy_media_export.json"))
                    media_count = len(export_data.get("codes_order", []))
        except Exception:
            pass

    return TaskOutputInfo(md_preview=md_preview, media_count=media_count)
