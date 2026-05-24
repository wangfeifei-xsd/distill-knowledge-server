from __future__ import annotations

import logging
import tempfile
from pathlib import Path

from app.config import get_runtime_config
from app.services import task_store
from app.services.task_logger import emit

logger = logging.getLogger(__name__)


async def dispatch(task: dict) -> None:
    """Main pipeline: Extract → LLM Compose → Package."""
    from app.extractors import get_extractor
    from app.services.llm_composer import compose
    from app.services.packager import package

    settings = get_runtime_config()
    file_path = Path(task["file_path"])
    file_type = task["file_type"]
    task_id = task["id"]

    # 1. Extract
    await emit(task_id, "extract", f"开始提取文件内容 ({file_type})")
    extractor = get_extractor(file_type)
    extracted = await extractor.extract(file_path, task_id)
    await emit(task_id, "extract", "文件内容提取完成")

    # 2. LLM Compose
    await emit(task_id, "llm", "开始 LLM 知识编排")
    result = await compose(extracted, settings, task_id)
    await emit(task_id, "llm", "LLM 知识编排完成")

    # 3. Package output
    await emit(task_id, "package", "开始打包输出产物")
    output_dir = settings.data_dir / "output" / task_id
    output_dir.mkdir(parents=True, exist_ok=True)

    md_path, media_path = package(
        output_dir=output_dir,
        filename=task["filename"],
        markdown=result.markdown,
        media_assets=result.media_assets,
    )
    await emit(task_id, "package", "打包完成")

    # 4. Clean up temp files created by extractors
    _cleanup_temp_assets(extracted.media_assets)

    # Update task with output paths
    await task_store.update_task(
        task_id,
        output_md=str(md_path),
        output_media=str(media_path) if media_path else None,
    )


def _cleanup_temp_assets(media_assets: list) -> None:
    """Remove temporary files created by extractors during extraction.

    Only deletes files that reside in the system temp directory to avoid
    accidentally removing uploaded originals (e.g. ImageExtractor reuses
    the upload path directly).
    """
    tmp_root = Path(tempfile.gettempdir())
    for asset in media_assets:
        p = Path(asset.temp_path)
        try:
            if p.is_file() and tmp_root in p.parents:
                p.unlink()
        except OSError:
            logger.debug("Failed to remove temp file: %s", p)
