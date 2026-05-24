from __future__ import annotations

from app.extractors.base import BaseExtractor


def get_extractor(file_type: str) -> BaseExtractor:
    if file_type == "pdf":
        from app.extractors.pdf_extractor import PdfExtractor
        return PdfExtractor()
    elif file_type == "docx":
        from app.extractors.docx_extractor import DocxExtractor
        return DocxExtractor()
    elif file_type == "xlsx":
        from app.extractors.xlsx_extractor import XlsxExtractor
        return XlsxExtractor()
    elif file_type == "image":
        from app.extractors.image_extractor import ImageExtractor
        return ImageExtractor()
    elif file_type == "video":
        from app.extractors.video_extractor import VideoExtractor
        return VideoExtractor()
    else:
        raise ValueError(f"Unsupported file type: {file_type}")
