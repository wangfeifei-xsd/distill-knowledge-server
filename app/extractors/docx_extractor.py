from __future__ import annotations

import asyncio
import logging
import tempfile
from pathlib import Path

from docx import Document

from app.extractors.base import BaseExtractor, ExtractedDocument, MediaAsset
from app.utils.image_normalize import mime_to_ext, normalize_image_bytes

logger = logging.getLogger(__name__)


class DocxExtractor(BaseExtractor):
    async def extract(self, file_path: Path, task_id: str | None = None) -> ExtractedDocument:
        from app.services.task_logger import emit

        if task_id:
            await emit(task_id, "extract", "开始解析 Word 文档")

        result = await asyncio.to_thread(self._extract_sync, file_path)

        if task_id:
            await emit(task_id, "extract", f"Word 文档解析完成 (段落: {result['para_count']}, 图片: {result['img_count']})")

        return result["document"]

    @staticmethod
    def _extract_sync(file_path: Path) -> dict:
        """同步解析 Word 文档，在线程池中执行。"""
        doc = Document(str(file_path))
        text_parts = []
        media_assets = []
        skipped_images: list[str] = []

        # Extract text from paragraphs
        for para in doc.paragraphs:
            if para.text.strip():
                text_parts.append(para.text.strip())

        # Extract tables
        for table_idx, table in enumerate(doc.tables):
            rows_text = []
            for row in table.rows:
                cells = [cell.text.strip() for cell in row.cells]
                rows_text.append(" | ".join(cells))
            if rows_text:
                header = rows_text[0]
                separator = " | ".join(["---"] * len(table.rows[0].cells))
                table_md = "\n".join([header, separator] + rows_text[1:])
                text_parts.append(f"\n[表格{table_idx + 1}]\n{table_md}")

        # Extract images
        img_idx = 0
        for rel in doc.part.rels.values():
            if "image" not in rel.reltype:
                continue
            try:
                image_data = rel.target_part.blob
                content_type = rel.target_part.content_type
                normalized = normalize_image_bytes(image_data, content_type)
                if normalized is None:
                    skipped_images.append(content_type)
                    continue

                png_data, out_mime = normalized
                tmp = tempfile.NamedTemporaryFile(
                    suffix=f".{mime_to_ext(out_mime)}",
                    delete=False,
                )
                tmp.write(png_data)
                tmp.close()

                img_idx += 1
                media_assets.append(
                    MediaAsset(
                        temp_path=tmp.name,
                        mime=out_mime,
                        title=f"Word文档图片{img_idx}",
                        context_hint="文档内嵌图片",
                    )
                )
            except Exception as e:
                logger.warning("Failed to extract docx image: %s", e)
                continue

        if skipped_images:
            formats = ", ".join(sorted(set(skipped_images)))
            text_parts.append(
                f"\n[提示] 文档中有 {len(skipped_images)} 张图片（{formats}）"
                "无法转换为 API 支持的格式，已跳过；正文与可转换图片仍会处理。"
            )
            logger.warning(
                "Skipped %d docx image(s) with unsupported formats: %s",
                len(skipped_images),
                formats,
            )

        return {
            "document": ExtractedDocument(
                text_content="\n\n".join(text_parts),
                media_assets=media_assets,
            ),
            "para_count": len(doc.paragraphs),
            "img_count": img_idx,
        }
