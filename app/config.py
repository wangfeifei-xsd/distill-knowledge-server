from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Optional

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """基础配置，从环境变量 / .env 加载。仅用于 host、port、data_dir 等启动参数。"""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    host: str = Field(default="0.0.0.0")
    port: int = Field(default=8000)
    data_dir: Path = Field(default=Path("./data"))

    # 以下为默认值，运行时会被 settings.json 覆盖
    llm_api_base: str = Field(default="https://api.openai.com/v1")
    llm_api_key: str = Field(default="")
    llm_model: str = Field(default="gpt-4o")
    llm_max_concurrent: int = Field(default=3)
    llm_media_batch_size: int = Field(default=10)

    whisper_mode: str = Field(default="api")
    whisper_api_base: str = Field(default="https://api.openai.com/v1")
    whisper_api_key: str = Field(default="")
    whisper_model: str = Field(default="whisper-1")

    video_scene_threshold: float = Field(default=0.4)
    video_min_interval_sec: int = Field(default=5)
    video_max_interval_sec: int = Field(default=60)

    worker_concurrency: int = Field(default=2)


@lru_cache
def get_settings() -> Settings:
    """获取基础启动配置（不可变）。"""
    return Settings()


class RuntimeConfig:
    """运行时配置管理器。

    优先读取 data/settings.json，缺失字段回退到环境变量默认值。
    处理链路应通过 get_runtime_config() 获取配置，而非直接用 get_settings()。
    """

    def __init__(self):
        self._base = get_settings()

    def _load_json(self) -> dict:
        path = self._base.data_dir / "settings.json"
        if not path.is_file():
            return {}
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            return {}

    @property
    def data_dir(self) -> Path:
        return self._base.data_dir

    # --- LLM ---
    @property
    def llm_api_base(self) -> str:
        data = self._load_json()
        return data.get("llm", {}).get("api_base") or self._base.llm_api_base

    @property
    def llm_api_key(self) -> str:
        data = self._load_json()
        return data.get("llm", {}).get("api_key") or self._base.llm_api_key

    @property
    def llm_model(self) -> str:
        data = self._load_json()
        return data.get("llm", {}).get("model") or self._base.llm_model

    @property
    def llm_max_concurrent(self) -> int:
        data = self._load_json()
        val = data.get("llm", {}).get("max_concurrent")
        return int(val) if val is not None else self._base.llm_max_concurrent

    @property
    def llm_media_batch_size(self) -> int:
        data = self._load_json()
        val = data.get("llm", {}).get("media_batch_size")
        return int(val) if val is not None else self._base.llm_media_batch_size

    # --- Whisper ---
    @property
    def whisper_mode(self) -> str:
        data = self._load_json()
        return data.get("whisper", {}).get("mode") or self._base.whisper_mode

    @property
    def whisper_api_base(self) -> str:
        data = self._load_json()
        return data.get("whisper", {}).get("api_base") or self._base.whisper_api_base

    @property
    def whisper_api_key(self) -> str:
        data = self._load_json()
        return data.get("whisper", {}).get("api_key") or self._base.whisper_api_key

    @property
    def whisper_model(self) -> str:
        data = self._load_json()
        return data.get("whisper", {}).get("model") or self._base.whisper_model

    # --- Video ---
    @property
    def video_scene_threshold(self) -> float:
        data = self._load_json()
        val = data.get("video", {}).get("scene_threshold")
        return float(val) if val is not None else self._base.video_scene_threshold

    @property
    def video_min_interval_sec(self) -> int:
        data = self._load_json()
        val = data.get("video", {}).get("min_interval_sec")
        return int(val) if val is not None else self._base.video_min_interval_sec

    @property
    def video_max_interval_sec(self) -> int:
        data = self._load_json()
        val = data.get("video", {}).get("max_interval_sec")
        return int(val) if val is not None else self._base.video_max_interval_sec

    # --- Worker ---
    @property
    def worker_concurrency(self) -> int:
        data = self._load_json()
        val = data.get("worker", {}).get("concurrency")
        return int(val) if val is not None else self._base.worker_concurrency


# 全局单例，每次属性访问都会重新读 settings.json，确保热更新生效
_runtime_config: Optional[RuntimeConfig] = None


def get_runtime_config() -> RuntimeConfig:
    """获取运行时配置（每次访问属性时实时读取 settings.json）。"""
    global _runtime_config
    if _runtime_config is None:
        _runtime_config = RuntimeConfig()
    return _runtime_config
