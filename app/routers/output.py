from __future__ import annotations

from pathlib import Path
from urllib.parse import quote

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse, PlainTextResponse

from app.config import get_settings
from app.services import task_store

router = APIRouter(prefix="/api/v1/tasks", tags=["output"])


def _content_disposition(filename: str) -> str:
    """构造 RFC 5987 兼容的 Content-Disposition 头，避免非 ASCII 文件名触发 500。

    HTTP 响应头要求 latin-1 可编码；直接把含中文的文件名塞进 filename="..."
    会让 Starlette 在写出响应时抛 UnicodeEncodeError，前端表现为 Internal Server Error。
    与 Starlette FileResponse 的实现一致：仅在文件名含非 ASCII 时使用 filename*。
    """
    quoted = quote(filename)
    if quoted == filename:
        return f'attachment; filename="{filename}"'
    return f"attachment; filename*=utf-8''{quoted}"


@router.get("/{task_id}/output")
async def download_output(task_id: str):
    """Download complete output package (ZIP containing .md + media.zip)."""
    row = await task_store.get_task(task_id)
    if row is None:
        raise HTTPException(status_code=404, detail="任务不存在")
    if row["status"] != "done":
        raise HTTPException(status_code=400, detail="任务尚未完成")

    settings = get_settings()
    output_dir = settings.data_dir / "output" / task_id
    if not output_dir.exists():
        raise HTTPException(status_code=404, detail="产物不存在")

    # Create a combined ZIP on the fly
    import io
    import zipfile

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for f in output_dir.iterdir():
            if f.is_file():
                zf.write(f, f.name)
    buf.seek(0)

    from fastapi.responses import StreamingResponse
    stem = Path(row["filename"]).stem
    return StreamingResponse(
        buf,
        media_type="application/zip",
        headers={"Content-Disposition": _content_disposition(f"{stem}_output.zip")},
    )


@router.get("/{task_id}/output/markdown")
async def download_markdown(task_id: str):
    row = await task_store.get_task(task_id)
    if row is None:
        raise HTTPException(status_code=404, detail="任务不存在")
    if row["status"] != "done" or not row.get("output_md"):
        raise HTTPException(status_code=400, detail="Markdown 产物不存在")

    md_path = Path(row["output_md"])
    if not md_path.is_file():
        raise HTTPException(status_code=404, detail="文件不存在")

    return FileResponse(
        md_path,
        media_type="text/markdown",
        filename=md_path.name,
    )


@router.get("/{task_id}/output/media")
async def download_media(task_id: str):
    row = await task_store.get_task(task_id)
    if row is None:
        raise HTTPException(status_code=404, detail="任务不存在")
    if row["status"] != "done" or not row.get("output_media"):
        raise HTTPException(status_code=400, detail="媒体产物不存在")

    media_path = Path(row["output_media"])
    if not media_path.is_file():
        raise HTTPException(status_code=404, detail="文件不存在")

    return FileResponse(
        media_path,
        media_type="application/zip",
        filename="media.zip",
    )


@router.get("/{task_id}/output/preview")
async def preview_markdown(task_id: str):
    row = await task_store.get_task(task_id)
    if row is None:
        raise HTTPException(status_code=404, detail="任务不存在")
    if row["status"] != "done" or not row.get("output_md"):
        raise HTTPException(status_code=400, detail="Markdown 产物不存在")

    md_path = Path(row["output_md"])
    if not md_path.is_file():
        raise HTTPException(status_code=404, detail="文件不存在")

    content = md_path.read_text(encoding="utf-8")
    return PlainTextResponse(content)
