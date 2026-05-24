from __future__ import annotations

import mimetypes
from pathlib import Path

from app.extractors.base import BaseExtractor, ExtractedDocument, MediaAsset


class ImageExtractor(BaseExtractor):
    async def extract(self, file_path: Path, task_id: str | None = None) -> ExtractedDocument:
        mime, _ = mimetypes.guess_type(str(file_path))
        if not mime:
            mime = "image/png"

        return ExtractedDocument(
            text_content="",
            media_assets=[
                MediaAsset(
                    temp_path=str(file_path),
                    mime=mime,
                    title=file_path.stem,
                    context_hint="原始图片",
                )
            ],
        )
