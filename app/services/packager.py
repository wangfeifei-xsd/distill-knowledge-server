from __future__ import annotations

import hashlib
import json
import secrets
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from app.extractors.base import MediaAsset


def package(
    output_dir: Path,
    filename: str,
    markdown: str,
    media_assets: list[MediaAsset],
) -> tuple[Path, Optional[Path]]:
    """Package markdown and media assets into output files.

    Returns (md_path, media_zip_path or None if no media).
    """
    # Write markdown
    stem = Path(filename).stem
    md_path = output_dir / f"{stem}.md"
    md_path.write_text(markdown, encoding="utf-8")

    if not media_assets:
        return md_path, None

    # Build media ZIP compatible with pathy-knowledge-server import-zip
    media_zip_path = output_dir / "media.zip"
    export_data = _build_export_json(media_assets)

    with zipfile.ZipFile(media_zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
        # Write control file
        zf.writestr(
            "pathy_media_export.json",
            json.dumps(export_data, ensure_ascii=False, indent=2),
        )
        # Write media objects
        for asset in media_assets:
            if asset.code and Path(asset.temp_path).is_file():
                rel = _object_rel_path(asset.code, _get_ext(asset.temp_path))
                zf.write(asset.temp_path, rel)

    return md_path, media_zip_path


def _build_export_json(media_assets: list[MediaAsset]) -> dict:
    now = datetime.now(timezone.utc).isoformat()
    items = {}
    codes_order = []

    for asset in media_assets:
        if not asset.code:
            continue
        code = asset.code
        codes_order.append(code)

        file_path = Path(asset.temp_path)
        data = file_path.read_bytes() if file_path.is_file() else b""
        sha = hashlib.sha256(data).hexdigest()
        ext = _get_ext(asset.temp_path)
        rel = _object_rel_path(code, ext)

        items[code] = {
            "manifest": {
                "code": code,
                "sha256": sha,
                "mime": asset.mime,
                "size": len(data),
                "rel_storage": rel,
                "title": asset.title,
                "original_name": file_path.name,
                "created_at": now,
            },
            "backrefs": [],
        }

    return {
        "version": 1,
        "exported_at": now,
        "codes_order": codes_order,
        "items": items,
    }


def generate_media_code() -> str:
    return secrets.token_hex(12)


def _object_rel_path(code: str, ext: str) -> str:
    return f"objects/{code[:2]}/{code[2:4]}/{code}{ext}"


def _get_ext(path: str) -> str:
    return Path(path).suffix.lower()
