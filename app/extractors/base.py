from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional


@dataclass
class MediaAsset:
    temp_path: str
    mime: str
    title: str = ""
    context_hint: str = ""
    code: Optional[str] = None  # Assigned by LLM Composer


@dataclass
class ExtractedDocument:
    text_content: str = ""
    media_assets: list[MediaAsset] = field(default_factory=list)


class BaseExtractor(ABC):
    @abstractmethod
    async def extract(self, file_path: Path, task_id: str | None = None) -> ExtractedDocument:
        ...
