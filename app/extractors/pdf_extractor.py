from __future__ import annotations

import asyncio
import tempfile
from pathlib import Path

import fitz  # pymupdf

from app.extractors.base import BaseExtractor, ExtractedDocument, MediaAsset


class PdfExtractor(BaseExtractor):
    async def extract(self, file_path: Path, task_id: str | None = None) -> ExtractedDocument:
        from app.services.task_logger import emit

        doc = await asyncio.to_thread(fitz.open, str(file_path))
        total_pages = len(doc)
        text_parts: list[str] = []
        media_assets: list[MediaAsset] = []

        for page_num in range(total_pages):
            page_text, page_assets = await asyncio.to_thread(
                self._extract_page, doc, page_num
            )
            if page_text:
                text_parts.append(page_text)
            media_assets.extend(page_assets)

            if task_id:
                await emit(task_id, "extract", f"PDF 第 {page_num + 1}/{total_pages} 页提取完成")

        doc.close()
        return ExtractedDocument(
            text_content="\n\n".join(text_parts),
            media_assets=media_assets,
        )

    @staticmethod
    def _extract_page(doc, page_num: int) -> tuple[str, list[MediaAsset]]:
        """同步提取单页内容，在线程池中执行。"""
        page = doc[page_num]
        text = page.get_text()
        page_text = f"[第{page_num + 1}页]\n{text.strip()}" if text.strip() else ""

        assets = []
        for img_idx, img in enumerate(page.get_images(full=True)):
            xref = img[0]
            try:
                pix = fitz.Pixmap(doc, xref)
                if pix.n > 4:  # CMYK
                    pix = fitz.Pixmap(fitz.csRGB, pix)

                tmp = tempfile.NamedTemporaryFile(suffix=".png", delete=False)
                pix.save(tmp.name)
                tmp.close()

                assets.append(
                    MediaAsset(
                        temp_path=tmp.name,
                        mime="image/png",
                        title=f"PDF第{page_num + 1}页图片{img_idx + 1}",
                        context_hint=f"第{page_num + 1}页",
                    )
                )
            except Exception:
                continue

        return page_text, assets
