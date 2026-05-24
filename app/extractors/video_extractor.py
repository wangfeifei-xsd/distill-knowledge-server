from __future__ import annotations

import asyncio
import concurrent.futures
import logging
import subprocess
import tempfile
from pathlib import Path

import cv2

from app.config import get_runtime_config
from app.extractors.base import BaseExtractor, ExtractedDocument, MediaAsset

logger = logging.getLogger(__name__)

# 独立线程池用于视频场景检测，避免长时间阻塞默认线程池
_video_executor = concurrent.futures.ThreadPoolExecutor(
    max_workers=2, thread_name_prefix="video-scene"
)


class VideoExtractor(BaseExtractor):
    async def extract(self, file_path: Path, task_id: str | None = None) -> ExtractedDocument:
        from app.services.task_logger import emit

        settings = get_runtime_config()

        if task_id:
            await emit(task_id, "extract", "开始视频处理：音频提取 + 场景检测并行执行")

        # Run audio extraction and scene detection in parallel
        transcript_task = asyncio.create_task(
            self._transcribe(file_path, settings, task_id)
        )
        screenshots_task = asyncio.get_event_loop().run_in_executor(
            _video_executor,
            self._detect_scenes,
            file_path,
            settings.video_scene_threshold,
            settings.video_min_interval_sec,
            settings.video_max_interval_sec,
        )

        transcript = await transcript_task
        screenshots = await screenshots_task

        if task_id:
            await emit(task_id, "extract", f"视频处理完成：转录文本 {len(transcript)} 字，截图 {len(screenshots)} 张")

        return ExtractedDocument(
            text_content=transcript,
            media_assets=screenshots,
        )

    async def _transcribe(self, file_path: Path, settings, task_id: str | None = None) -> str:
        """提取音频并转文字，根据 whisper_mode 选择 API 或本地模式。"""
        from app.services.task_logger import emit

        if task_id:
            await emit(task_id, "extract", "正在从视频中提取音频...")

        # 用 ffmpeg 提取音频
        audio_tmp = tempfile.NamedTemporaryFile(suffix=".mp3", delete=False)
        audio_tmp.close()

        proc = await asyncio.create_subprocess_exec(
            "ffmpeg", "-i", str(file_path),
            "-vn", "-acodec", "libmp3lame", "-q:a", "4",
            "-y", audio_tmp.name,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
        )
        await proc.wait()

        if proc.returncode != 0:
            logger.warning("ffmpeg 音频提取失败: %s", file_path)
            if task_id:
                await emit(task_id, "extract", "音频提取失败，跳过转录")
            return ""

        if task_id:
            await emit(task_id, "extract", "音频提取完成，开始 Whisper 转录...")

        try:
            if settings.whisper_mode == "local":
                result = await self._transcribe_local(audio_tmp.name)
            else:
                result = await self._transcribe_api(audio_tmp.name, settings)
            if task_id:
                await emit(task_id, "extract", f"Whisper 转录完成 ({len(result)} 字)")
            return result
        finally:
            Path(audio_tmp.name).unlink(missing_ok=True)

    async def _transcribe_api(self, audio_path: str, settings) -> str:
        """通过 OpenAI 兼容 API 转录。"""
        try:
            from openai import AsyncOpenAI

            client = AsyncOpenAI(
                api_key=settings.whisper_api_key or settings.llm_api_key,
                base_url=settings.whisper_api_base or settings.llm_api_base,
            )

            with open(audio_path, "rb") as f:
                response = await client.audio.transcriptions.create(
                    model=settings.whisper_model,
                    file=f,
                    response_format="verbose_json",
                    timestamp_granularities=["segment"],
                )

            parts = []
            if hasattr(response, "segments") and response.segments:
                for seg in response.segments:
                    ts = _format_time(seg.get("start", 0) if isinstance(seg, dict) else seg.start)
                    text = seg.get("text", "") if isinstance(seg, dict) else seg.text
                    parts.append(f"[{ts}] {text.strip()}")
            else:
                parts.append(response.text if hasattr(response, "text") else str(response))

            return "\n".join(parts)
        except Exception as e:
            logger.error("Whisper API 转录失败: %s", e)
            return ""

    async def _transcribe_local(self, audio_path: str) -> str:
        """使用本地 whisper 模型转录。"""
        try:
            import whisper
        except ImportError:
            logger.error("本地 whisper 模式需要安装 openai-whisper: pip install openai-whisper")
            return ""

        try:
            # 在线程池中运行，避免阻塞事件循环
            result = await asyncio.to_thread(self._run_local_whisper, audio_path)
            return result
        except Exception as e:
            logger.error("本地 Whisper 转录失败: %s", e)
            return ""

    def _run_local_whisper(self, audio_path: str) -> str:
        """实际执行本地 whisper 推理（CPU/GPU 密集，在线程中运行）。"""
        import whisper

        model = whisper.load_model("base")
        result = model.transcribe(audio_path, verbose=False)

        parts = []
        for seg in result.get("segments", []):
            ts = _format_time(seg["start"])
            parts.append(f"[{ts}] {seg['text'].strip()}")

        if not parts and result.get("text"):
            parts.append(result["text"])

        return "\n".join(parts)

    def _detect_scenes(
        self,
        file_path: Path,
        threshold: float,
        min_interval: int,
        max_interval: int,
    ) -> list[MediaAsset]:
        """Detect scene changes using histogram comparison."""
        cap = cv2.VideoCapture(str(file_path))
        if not cap.isOpened():
            logger.error("Cannot open video: %s", file_path)
            return []

        fps = cap.get(cv2.CAP_PROP_FPS) or 30
        total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
        duration = total_frames / fps

        # Sample at 2 fps for efficiency
        sample_interval = max(1, int(fps / 2))

        prev_hist = None
        last_screenshot_time = -max_interval  # Force first screenshot
        screenshots = []

        frame_idx = 0
        while True:
            ret, frame = cap.read()
            if not ret:
                break

            current_time = frame_idx / fps

            if frame_idx % sample_interval == 0:
                # Compute histogram
                gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
                hist = cv2.calcHist([gray], [0], None, [256], [0, 256])
                cv2.normalize(hist, hist)

                should_capture = False

                if prev_hist is not None:
                    diff = cv2.compareHist(prev_hist, hist, cv2.HISTCMP_BHATTACHARYYA)
                    time_since_last = current_time - last_screenshot_time

                    if diff > threshold and time_since_last >= min_interval:
                        should_capture = True
                    elif time_since_last >= max_interval:
                        should_capture = True
                else:
                    should_capture = True  # First frame

                if should_capture:
                    tmp = tempfile.NamedTemporaryFile(
                        suffix=".jpg", delete=False
                    )
                    cv2.imwrite(tmp.name, frame)
                    tmp.close()

                    ts_str = _format_time(current_time)
                    screenshots.append(
                        MediaAsset(
                            temp_path=tmp.name,
                            mime="image/jpeg",
                            title=f"场景截图 {ts_str}",
                            context_hint=f"视频时间 {ts_str}",
                        )
                    )
                    last_screenshot_time = current_time

                prev_hist = hist

            frame_idx += 1

        cap.release()
        return screenshots


def _format_time(seconds: float) -> str:
    h = int(seconds // 3600)
    m = int((seconds % 3600) // 60)
    s = int(seconds % 60)
    if h > 0:
        return f"{h:02d}:{m:02d}:{s:02d}"
    return f"{m:02d}:{s:02d}"
