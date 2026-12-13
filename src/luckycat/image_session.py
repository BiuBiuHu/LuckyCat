"""会话内临时图片：仅存 internal/tmp，处理后删除，不进仓库。"""

from __future__ import annotations

import base64
import os
import re
import shutil
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from . import paths

_lock = threading.Lock()
_SAFE = re.compile(r"[^a-zA-Z0-9._-]+")
_TTL_S = 30 * 60
_MAX_IMAGES = 3


def _images_home() -> Path:
    d = paths.INTERNAL / "tmp" / "session_images"
    d.mkdir(parents=True, exist_ok=True)
    # 防止被 git 收录
    gi = d / ".gitignore"
    if not gi.exists():
        gi.write_text("*\n!.gitignore\n", encoding="utf-8")
    return d


def _safe(s: str) -> str:
    return _SAFE.sub("_", (s or "").strip())[:48] or "sess"


def session_dir(session_id: str) -> Path:
    d = _images_home() / _safe(session_id)
    d.mkdir(parents=True, exist_ok=True)
    return d


def cleanup_expired() -> None:
    home = _images_home()
    now = time.time()
    for d in home.iterdir():
        if not d.is_dir():
            continue
        meta = d / "meta.json"
        try:
            import json

            m = json.loads(meta.read_text(encoding="utf-8")) if meta.exists() else {}
            exp = float(m.get("expires_at") or 0)
            if exp and exp < now:
                shutil.rmtree(d, ignore_errors=True)
                continue
            # 无 meta：按目录 mtime
            if not exp and now - d.stat().st_mtime > _TTL_S:
                shutil.rmtree(d, ignore_errors=True)
        except Exception:  # noqa: BLE001
            pass


def create_session(prefix: str = "img") -> str:
    cleanup_expired()
    return f"{prefix}-{uuid.uuid4().hex[:12]}"


def put_image(
    session_id: str,
    *,
    data: bytes,
    mime: str = "image/jpeg",
    name: str | None = None,
    artifact: str | None = None,
) -> dict[str, Any]:
    if not data:
        raise ValueError("空图片")
    if len(data) > 12 * 1024 * 1024:
        raise ValueError("图片过大（>12MB）")
    d = session_dir(session_id)
    with _lock:
        existing = list(d.glob("img-*"))
        if len(existing) >= _MAX_IMAGES:
            raise ValueError(f"同一会话最多 {_MAX_IMAGES} 张图")
        img_id = uuid.uuid4().hex[:10]
        ext = {".png": ".png", "image/png": ".png", "image/webp": ".webp", "image/gif": ".gif"}.get(
            mime, ".jpg"
        )
        path = d / f"img-{img_id}{ext}"
        path.write_bytes(data)
        import json

        meta_path = d / "meta.json"
        meta: dict[str, Any] = {}
        if meta_path.exists():
            try:
                meta = json.loads(meta_path.read_text(encoding="utf-8")) or {}
            except Exception:  # noqa: BLE001
                meta = {}
        images = list(meta.get("images") or [])
        row: dict[str, Any] = {
            "id": img_id,
            "path": path.name,
            "mime": mime,
            "name": (name or path.name)[:80],
            "bytes": len(data),
            "created_at": time.time(),
        }
        art = (artifact or "").strip()
        if art and "/" not in art and "\\" not in art and not art.startswith("."):
            row["artifact"] = art[:120]
        images.append(row)
        meta.update(
            {
                "session_id": session_id,
                "expires_at": time.time() + _TTL_S,
                "images": images,
            }
        )
        meta_path.write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
    return row


def put_data_url(
    session_id: str,
    data_url: str,
    *,
    name: str | None = None,
    artifact: str | None = None,
) -> dict[str, Any]:
    url = (data_url or "").strip()
    if not url.startswith("data:image/") or ";base64," not in url:
        raise ValueError("仅支持 data:image/*;base64")
    header, _, b64 = url.partition(",")
    mime = header[5:].split(";", 1)[0] or "image/jpeg"
    try:
        raw = base64.b64decode(b64, validate=False)
    except Exception as e:  # noqa: BLE001
        raise ValueError("图片 base64 无效") from e
    return put_image(session_id, data=raw, mime=mime, name=name, artifact=artifact)


def list_images(session_id: str) -> list[dict[str, Any]]:
    import json

    meta_path = session_dir(session_id) / "meta.json"
    if not meta_path.exists():
        return []
    try:
        meta = json.loads(meta_path.read_text(encoding="utf-8")) or {}
    except Exception:  # noqa: BLE001
        return []
    return list(meta.get("images") or [])


def get_image_bytes(session_id: str, image_id: str | None = None) -> tuple[bytes, str, dict[str, Any]]:
    images = list_images(session_id)
    if not images:
        raise FileNotFoundError("会话内没有临时图片")
    row = None
    if image_id:
        for it in images:
            if it.get("id") == image_id:
                row = it
                break
        if row is None:
            raise FileNotFoundError(f"图片不存在：{image_id}")
    else:
        row = images[-1]
    path = session_dir(session_id) / str(row["path"])
    if not path.is_file():
        raise FileNotFoundError("临时图片文件已丢失")
    return path.read_bytes(), str(row.get("mime") or "image/jpeg"), row


def as_data_url(session_id: str, image_id: str | None = None) -> str:
    raw, mime, _ = get_image_bytes(session_id, image_id)
    b64 = base64.b64encode(raw).decode("ascii")
    return f"data:{mime};base64,{b64}"


def set_artifacts(session_id: str, artifacts: list[str]) -> None:
    """按顺序给会话图写入 artifact（会话产物文件名），供识图工具引用。"""
    import json

    meta_path = session_dir(session_id) / "meta.json"
    if not meta_path.exists():
        return
    with _lock:
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8")) or {}
        except Exception:  # noqa: BLE001
            return
        images = list(meta.get("images") or [])
        for i, it in enumerate(images):
            if i >= len(artifacts):
                break
            art = (artifacts[i] or "").strip()
            if art and "/" not in art and "\\" not in art and not art.startswith("."):
                it["artifact"] = art[:120]
        meta["images"] = images
        meta_path.write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")


def destroy_session(session_id: str) -> None:
    d = _images_home() / _safe(session_id)
    if d.exists():
        shutil.rmtree(d, ignore_errors=True)
