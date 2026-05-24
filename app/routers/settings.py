from __future__ import annotations

import json
from pathlib import Path

from fastapi import APIRouter

from app.config import get_settings, get_runtime_config
from app.models.schemas import SettingsPayload

router = APIRouter(prefix="/api/v1", tags=["settings"])


def _settings_file() -> Path:
    return get_settings().data_dir / "settings.json"


def _load_settings_json() -> dict:
    path = _settings_file()
    if not path.is_file():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return {}


def _save_settings_json(data: dict) -> None:
    path = _settings_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def _mask_key(key: str | None) -> str | None:
    if not key:
        return key
    if len(key) <= 8:
        return "***"
    return key[:4] + "***" + key[-4:]


@router.get("/settings")
async def get_settings_api():
    """返回当前生效的运行时配置（合并 settings.json + 环境变量默认值）。"""
    rc = get_runtime_config()
    data = {
        "llm": {
            "api_base": rc.llm_api_base,
            "api_key": _mask_key(rc.llm_api_key),
            "model": rc.llm_model,
            "max_concurrent": rc.llm_max_concurrent,
        },
        "whisper": {
            "mode": rc.whisper_mode,
            "api_base": rc.whisper_api_base,
            "api_key": _mask_key(rc.whisper_api_key),
            "model": rc.whisper_model,
        },
        "video": {
            "scene_threshold": rc.video_scene_threshold,
            "min_interval_sec": rc.video_min_interval_sec,
            "max_interval_sec": rc.video_max_interval_sec,
        },
        "worker": {
            "concurrency": rc.worker_concurrency,
        },
    }
    return data


@router.put("/settings")
async def update_settings(payload: SettingsPayload):
    """更新 settings.json，立即对后续任务生效。"""
    current = _load_settings_json()
    update = payload.model_dump(exclude_none=True)

    for section, values in update.items():
        if isinstance(values, dict):
            if section not in current:
                current[section] = {}
            # 过滤掉含脱敏标记的字段，避免把 "sk-1***abcd" 写回
            for k, v in values.items():
                if isinstance(v, str) and "***" in v:
                    continue
                current[section][k] = v
        else:
            current[section] = values

    _save_settings_json(current)

    # 如果 worker 并发数变更，动态调整 worker 数量
    if "worker" in update and "concurrency" in update.get("worker", {}):
        from app.services.task_queue import resize_workers
        await resize_workers()

    return {"message": "配置已更新"}
