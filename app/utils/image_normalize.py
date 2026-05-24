"""将图片规范为视觉 LLM API 支持的格式（png/jpeg/gif/webp）。"""

from __future__ import annotations

import logging
import platform
import shutil
import subprocess
import tempfile
from io import BytesIO
from pathlib import Path

logger = logging.getLogger(__name__)

# SiliconFlow / OpenAI 视觉接口支持的格式
LLM_SUPPORTED_MIMES = frozenset({
    "image/png",
    "image/jpeg",
    "image/jpg",
    "image/gif",
    "image/webp",
})

_MIME_TO_EXT: dict[str, str] = {
    "image/png": "png",
    "image/jpeg": "jpg",
    "image/jpg": "jpg",
    "image/gif": "gif",
    "image/webp": "webp",
    "image/x-wmf": "wmf",
    "image/x-emf": "emf",
    "image/wmf": "wmf",
    "image/emf": "emf",
    "image/bmp": "bmp",
    "image/x-ms-bmp": "bmp",
    "image/tiff": "tiff",
}


def is_llm_supported_image(mime: str) -> bool:
    return _normalize_mime(mime) in LLM_SUPPORTED_MIMES


def mime_to_ext(mime: str) -> str:
    return _MIME_TO_EXT.get(_normalize_mime(mime), "bin")


def normalize_image_bytes(data: bytes, mime: str) -> tuple[bytes, str] | None:
    """将图片转为 API 可接受的格式；失败返回 None。"""
    mime = _normalize_mime(mime)
    if is_llm_supported_image(mime):
        if mime == "image/jpg":
            mime = "image/jpeg"
        return data, mime

    ext = mime_to_ext(mime)
    for converter in (
        _convert_pillow,
        _convert_pymupdf,
        _convert_qlmanage,
        _convert_libreoffice,
        _convert_imagemagick,
        _convert_inkscape,
    ):
        result = converter(data, ext)
        if result is not None:
            logger.info(
                "Converted %s image to PNG via %s",
                mime,
                converter.__name__,
            )
            return result

    logger.warning("Unsupported image format %s, skipping", mime)
    return None


def _normalize_mime(mime: str) -> str:
    return (mime or "").lower().split(";")[0].strip()


def _convert_pillow(data: bytes, ext: str) -> tuple[bytes, str] | None:
    try:
        from PIL import Image
    except ImportError:
        return None

    try:
        img = Image.open(BytesIO(data))
        if getattr(img, "n_frames", 1) > 1:
            img.seek(0)
        if img.mode in ("RGBA", "LA", "P"):
            background = Image.new("RGB", img.size, (255, 255, 255))
            if img.mode == "P":
                img = img.convert("RGBA")
            background.paste(img, mask=img.split()[-1] if img.mode in ("RGBA", "LA") else None)
            img = background
        elif img.mode != "RGB":
            img = img.convert("RGB")
        out = BytesIO()
        img.save(out, format="PNG")
        return out.getvalue(), "image/png"
    except Exception:
        return None


def _convert_pymupdf(data: bytes, ext: str) -> tuple[bytes, str] | None:
    if ext not in ("wmf", "emf", "bmp", "tiff", "tif"):
        return None
    try:
        import fitz
    except ImportError:
        return None

    try:
        doc = fitz.open(stream=data, filetype=ext)
        if doc.page_count < 1:
            doc.close()
            return None
        pix = doc[0].get_pixmap()
        png_bytes = pix.tobytes("png")
        doc.close()
        return png_bytes, "image/png"
    except Exception:
        return None


def _convert_qlmanage(data: bytes, ext: str) -> tuple[bytes, str] | None:
    """macOS Quick Look 缩略图（对部分 WMF/EMF 有效）。"""
    if platform.system() != "Darwin":
        return None

    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        src = tmp_path / f"image.{ext}"
        src.write_bytes(data)
        try:
            subprocess.run(
                ["qlmanage", "-t", "-s", "1200", "-o", str(tmp_path), str(src)],
                capture_output=True,
                timeout=60,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            return None

        png_candidates = sorted(tmp_path.glob("*.png"))
        if not png_candidates:
            return None
        return png_candidates[0].read_bytes(), "image/png"


def _convert_libreoffice(data: bytes, ext: str) -> tuple[bytes, str] | None:
    for cmd in ("soffice", "libreoffice"):
        if not shutil.which(cmd):
            continue
        result = _convert_via_office_cmd(cmd, data, ext)
        if result is not None:
            return result
    mac_path = "/Applications/LibreOffice.app/Contents/MacOS/soffice"
    if Path(mac_path).is_file():
        return _convert_via_office_cmd(mac_path, data, ext)
    return None


def _convert_via_office_cmd(cmd: str, data: bytes, ext: str) -> tuple[bytes, str] | None:
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        src = tmp_path / f"image.{ext}"
        src.write_bytes(data)
        try:
            subprocess.run(
                [cmd, "--headless", "--convert-to", "png", str(src), "--outdir", str(tmp_path)],
                capture_output=True,
                timeout=120,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            return None

        png_files = sorted(tmp_path.glob("*.png"))
        if not png_files:
            return None
        return png_files[0].read_bytes(), "image/png"


def _convert_imagemagick(data: bytes, ext: str) -> tuple[bytes, str] | None:
    for cmd in ("magick", "convert"):
        if not shutil.which(cmd):
            continue
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            src = tmp_path / f"image.{ext}"
            dst = tmp_path / "output.png"
            src.write_bytes(data)
            try:
                args = [cmd, str(src), str(dst)] if cmd == "convert" else [cmd, str(src), str(dst)]
                subprocess.run(args, capture_output=True, timeout=60, check=False)
            except (OSError, subprocess.TimeoutExpired):
                continue
            if dst.is_file():
                return dst.read_bytes(), "image/png"
    return None


def _convert_inkscape(data: bytes, ext: str) -> tuple[bytes, str] | None:
    if not shutil.which("inkscape"):
        return None
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        src = tmp_path / f"image.{ext}"
        dst = tmp_path / "output.png"
        src.write_bytes(data)
        try:
            subprocess.run(
                ["inkscape", str(src), "--export-type=png", f"--export-filename={dst}"],
                capture_output=True,
                timeout=60,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            return None
        if dst.is_file():
            return dst.read_bytes(), "image/png"
    return None
