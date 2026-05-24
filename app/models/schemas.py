from __future__ import annotations

from enum import Enum
from typing import Optional

from pydantic import BaseModel


class TaskStatus(str, Enum):
    pending = "pending"
    processing = "processing"
    done = "done"
    failed = "failed"
    cancelled = "cancelled"


class TaskOutputInfo(BaseModel):
    md_preview: Optional[str] = None
    media_count: int = 0


class TaskResponse(BaseModel):
    task_id: str
    filename: str
    title: Optional[str] = None
    file_type: str
    status: TaskStatus
    created_at: str
    started_at: Optional[str] = None
    finished_at: Optional[str] = None
    error: Optional[str] = None
    output: Optional[TaskOutputInfo] = None


class TaskListResponse(BaseModel):
    total: int
    items: list[TaskResponse]


class StatsResponse(BaseModel):
    pending: int = 0
    processing: int = 0
    done: int = 0
    failed: int = 0
    cancelled: int = 0


class LLMSettings(BaseModel):
    api_base: Optional[str] = None
    api_key: Optional[str] = None
    model: Optional[str] = None
    max_concurrent: Optional[int] = None


class WhisperSettings(BaseModel):
    mode: Optional[str] = None
    api_base: Optional[str] = None
    api_key: Optional[str] = None
    model: Optional[str] = None


class VideoSettings(BaseModel):
    scene_threshold: Optional[float] = None
    min_interval_sec: Optional[int] = None
    max_interval_sec: Optional[int] = None


class WorkerSettings(BaseModel):
    concurrency: Optional[int] = None


class SettingsPayload(BaseModel):
    llm: Optional[LLMSettings] = None
    whisper: Optional[WhisperSettings] = None
    video: Optional[VideoSettings] = None
    worker: Optional[WorkerSettings] = None
