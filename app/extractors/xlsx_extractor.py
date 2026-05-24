from __future__ import annotations

import asyncio
from pathlib import Path

from openpyxl import load_workbook

from app.extractors.base import BaseExtractor, ExtractedDocument


class XlsxExtractor(BaseExtractor):
    async def extract(self, file_path: Path, task_id: str | None = None) -> ExtractedDocument:
        from app.services.task_logger import emit

        if task_id:
            await emit(task_id, "extract", "开始解析 Excel 文件")

        text_content, sheet_count = await asyncio.to_thread(self._extract_sync, file_path)

        if task_id:
            await emit(task_id, "extract", f"Excel 解析完成 (工作表数: {sheet_count})")

        return ExtractedDocument(text_content=text_content, media_assets=[])

    @staticmethod
    def _extract_sync(file_path: Path) -> tuple[str, int]:
        """同步解析 Excel，在线程池中执行。"""
        wb = load_workbook(str(file_path), read_only=True, data_only=True)
        text_parts = []
        sheet_count = len(wb.sheetnames)

        for sheet_name in wb.sheetnames:
            ws = wb[sheet_name]
            rows = []
            for row in ws.iter_rows(values_only=True):
                cells = [str(c) if c is not None else "" for c in row]
                if any(cells):
                    rows.append(cells)

            if not rows:
                continue

            # Build markdown table
            header = " | ".join(rows[0])
            separator = " | ".join(["---"] * len(rows[0]))
            body_rows = [" | ".join(r) for r in rows[1:]]
            table_md = "\n".join([header, separator] + body_rows)
            text_parts.append(f"## Sheet: {sheet_name}\n\n{table_md}")

        wb.close()
        return "\n\n".join(text_parts), sheet_count
