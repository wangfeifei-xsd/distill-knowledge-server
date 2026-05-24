from __future__ import annotations

import asyncio
import base64
import logging
from dataclasses import dataclass, field
from pathlib import Path

from openai import AsyncOpenAI

from app.config import RuntimeConfig, get_runtime_config
from app.extractors.base import ExtractedDocument, MediaAsset
from app.services.packager import generate_media_code
from app.utils.image_normalize import is_llm_supported_image, normalize_image_bytes

logger = logging.getLogger(__name__)

# LLM 并发信号量，按 llm_max_concurrent 限流
_semaphore: asyncio.Semaphore | None = None
_semaphore_limit: int = 0


def _filter_llm_image_assets(assets: list[MediaAsset]) -> list[MediaAsset]:
    """仅保留视觉 API 支持的图片；尝试现场转换，失败则跳过。"""
    result: list[MediaAsset] = []
    for asset in assets:
        if not asset.mime.startswith("image/"):
            continue
        path = Path(asset.temp_path)
        if not path.is_file():
            continue
        data = path.read_bytes()
        if is_llm_supported_image(asset.mime):
            result.append(asset)
            continue
        normalized = normalize_image_bytes(data, asset.mime)
        if normalized is None:
            logger.warning(
                "Skipping unsupported image for LLM: %s (%s)",
                asset.temp_path,
                asset.mime,
            )
            continue
        png_data, out_mime = normalized
        try:
            path.write_bytes(png_data)
            asset.mime = out_mime
            result.append(asset)
        except OSError as e:
            logger.warning("Failed to write normalized image %s: %s", asset.temp_path, e)
    return result


def _get_semaphore() -> asyncio.Semaphore:
    global _semaphore, _semaphore_limit
    config = get_runtime_config()
    limit = config.llm_max_concurrent
    if _semaphore is None or _semaphore_limit != limit:
        _semaphore = asyncio.Semaphore(limit)
        _semaphore_limit = limit
    return _semaphore


@dataclass
class ComposeResult:
    markdown: str
    media_assets: list[MediaAsset] = field(default_factory=list)


async def compose(extracted: ExtractedDocument, settings: RuntimeConfig, task_id: str | None = None) -> ComposeResult:
    """Use multimodal LLM to generate structured Markdown from extracted content."""
    from app.services.task_logger import emit

    # Assign media codes
    for asset in extracted.media_assets:
        asset.code = generate_media_code()

    # If no text and no media, return empty
    if not extracted.text_content and not extracted.media_assets:
        return ComposeResult(markdown="")

    image_assets = await asyncio.to_thread(_filter_llm_image_assets, extracted.media_assets)
    batch_size = settings.llm_media_batch_size

    # 图片数量在阈值内，走单次调用
    if len(image_assets) <= batch_size:
        if task_id:
            await emit(task_id, "llm", f"调用 LLM 处理 (图片数: {len(image_assets)})")
        markdown = await _call_llm(extracted, image_assets, settings)
    else:
        # 分批调用，每批最多 batch_size 张图片
        markdown = await _compose_batched(extracted, image_assets, batch_size, settings, task_id)

    return ComposeResult(
        markdown=markdown,
        media_assets=extracted.media_assets,
    )


async def _compose_batched(
    extracted: ExtractedDocument,
    image_assets: list[MediaAsset],
    batch_size: int,
    settings: RuntimeConfig,
    task_id: str | None = None,
) -> str:
    """分批调用 LLM 处理大量图片，最后拼接结果。"""
    from app.services.task_logger import emit

    batches = [
        image_assets[i:i + batch_size]
        for i in range(0, len(image_assets), batch_size)
    ]
    total_batches = len(batches)

    parts: list[str] = []
    for idx, batch in enumerate(batches, 1):
        if task_id:
            await emit(task_id, "llm", f"LLM 第 {idx}/{total_batches} 批处理中 (图片数: {len(batch)})")
        md = await _call_llm(
            extracted, batch, settings,
            batch_hint=f"第 {idx}/{total_batches} 批图片",
        )
        parts.append(md)
        if task_id:
            await emit(task_id, "llm", f"LLM 第 {idx}/{total_batches} 批处理完成")

    # 如果只有一批实际产出，直接返回
    if len(parts) == 1:
        return parts[0]

    # 多批结果用分隔拼接
    return "\n\n".join(parts)


async def _call_llm(
    extracted: ExtractedDocument,
    image_assets: list[MediaAsset],
    settings: RuntimeConfig,
    batch_hint: str | None = None,
) -> str:
    """单次 LLM 调用，处理指定的图片子集。"""
    semaphore = _get_semaphore()
    async with semaphore:
        client = AsyncOpenAI(
            api_key=settings.llm_api_key,
            base_url=settings.llm_api_base,
        )

        messages = _build_messages(extracted, image_assets, batch_hint)

        response = await client.chat.completions.create(
            model=settings.llm_model,
            messages=messages,
            max_tokens=8000,
            temperature=0.3,
        )

        return response.choices[0].message.content or ""


def _build_messages(
    extracted: ExtractedDocument,
    image_assets: list[MediaAsset],
    batch_hint: str | None = None,
) -> list[dict]:
    system_prompt = _build_system_prompt(image_assets, batch_hint)
    user_content = _build_user_content(extracted, image_assets)

    return [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_content},
    ]


def _build_system_prompt(
    image_assets: list[MediaAsset],
    batch_hint: str | None = None,
) -> str:
    media_instruction = ""
    if image_assets:
        media_instruction = """
你会收到一些图片资源，每张图片都有一个对应的 media code。
在生成 Markdown 时，你必须在内容与图片相关的位置插入媒体占位符，格式为：![[MEDIA:code]]
不要遗漏任何媒体资源，每个 code 都必须在文章中被引用至少一次。
"""

    batch_instruction = ""
    if batch_hint:
        batch_instruction = f"""
注意：当前处理的是 {batch_hint}。请只为本批次提供的图片生成对应内容和引用。
"""

    return f"""你是一个知识整理专家。你的任务是将提供的原始内容整理成结构化的 Markdown 知识文章。

要求：
1. 使用 ATX 标题（#、##、###）组织内容层次
2. 内容要完整、准确，不要遗漏重要信息
3. 语言流畅，逻辑清晰
4. 如果原始内容有时间线（如视频转录），按时间顺序组织
{media_instruction}{batch_instruction}
直接输出 Markdown 内容，不要包含代码块标记。"""


def _build_user_content(
    extracted: ExtractedDocument,
    image_assets: list[MediaAsset],
) -> list[dict]:
    """Build multimodal user message content."""
    content_parts = []

    # Text part
    if extracted.text_content:
        content_parts.append({
            "type": "text",
            "text": f"以下是需要整理的原始内容：\n\n{extracted.text_content}",
        })

    # Media parts
    if image_assets:
        media_desc = "以下是关联的媒体资源：\n"
        for asset in image_assets:
            media_desc += f"- code: {asset.code}, 标题: {asset.title}, 位置提示: {asset.context_hint}\n"
        content_parts.append({"type": "text", "text": media_desc})

        # Add images as base64
        for asset in image_assets:
            path = Path(asset.temp_path)
            if not path.is_file():
                continue
            if not is_llm_supported_image(asset.mime):
                logger.warning(
                    "Skipping image with unsupported mime for LLM: %s",
                    asset.mime,
                )
                continue
            try:
                data = path.read_bytes()
                b64 = base64.b64encode(data).decode("utf-8")
                mime = asset.mime if asset.mime != "image/jpg" else "image/jpeg"
                content_parts.append({
                    "type": "image_url",
                    "image_url": {
                        "url": f"data:{mime};base64,{b64}",
                        "detail": "low",
                    },
                })
                content_parts.append({
                    "type": "text",
                    "text": f"(上图 code: {asset.code})",
                })
            except Exception as e:
                logger.warning("Failed to encode image %s: %s", asset.temp_path, e)

    if not content_parts:
        content_parts.append({"type": "text", "text": "无内容"})

    return content_parts
