"""微信 iLink 入站图片：CDN 下载 + AES-128-ECB 解密（对照 openclaw-weixin）。"""

from __future__ import annotations

import base64
import re
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from cryptography.hazmat.primitives.padding import PKCS7

# 协议默认 CDN（docs/protocol.md）
DEFAULT_CDN_BASE = "https://novac2c.cdn.weixin.qq.com/c2c"
MessageItemType_IMAGE = 2
_MAX_BYTES = 12 * 1024 * 1024

_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _fetch_bytes(url: str, *, timeout: float = 60.0) -> bytes:
    req = urllib.request.Request(url, method="GET")
    try:
        with _OPENER.open(req, timeout=timeout) as resp:
            data = resp.read(_MAX_BYTES + 1)
    except urllib.error.HTTPError as e:
        raw = e.read()[:200].decode("utf-8", errors="replace")
        raise RuntimeError(f"CDN HTTP {e.code}: {raw}") from e
    if len(data) > _MAX_BYTES:
        raise RuntimeError("图片过大")
    return data


def build_cdn_download_url(encrypt_query_param: str, cdn_base_url: str) -> str:
    base = (cdn_base_url or DEFAULT_CDN_BASE).rstrip("/")
    return f"{base}/download?encrypted_query_param={urllib.parse.quote(encrypt_query_param, safe='')}"


def parse_aes_key(*, aeskey_hex: str | None = None, aes_key_b64: str | None = None) -> bytes:
    """image_item.aeskey（32 hex）优先；否则 media.aes_key（base64 raw16 或 base64(hex32)）。"""
    if aeskey_hex:
        h = re.sub(r"\s+", "", aeskey_hex.strip())
        if re.fullmatch(r"[0-9a-fA-F]{32}", h):
            return bytes.fromhex(h)
        raise ValueError("aeskey 须为 32 位 hex")
    if not aes_key_b64:
        raise ValueError("缺少 AES key")
    raw = base64.b64decode(aes_key_b64)
    if len(raw) == 16:
        return raw
    if len(raw) == 32 and re.fullmatch(rb"[0-9a-fA-F]{32}", raw):
        return bytes.fromhex(raw.decode("ascii"))
    raise ValueError(f"aes_key 长度异常：{len(raw)}")


def decrypt_aes_ecb(ciphertext: bytes, key: bytes) -> bytes:
    if len(key) != 16:
        raise ValueError("AES key 须 16 字节")
    cipher = Cipher(algorithms.AES(key), modes.ECB())
    decryptor = cipher.decryptor()
    padded = decryptor.update(ciphertext) + decryptor.finalize()
    unpadder = PKCS7(128).unpadder()
    return unpadder.update(padded) + unpadder.finalize()


def download_and_decrypt_image_item(
    image_item: dict[str, Any],
    *,
    cdn_base_url: str = DEFAULT_CDN_BASE,
) -> bytes:
    if not isinstance(image_item, dict):
        raise ValueError("无效 image_item")
    media = image_item.get("media") if isinstance(image_item.get("media"), dict) else {}
    full_url = str(media.get("full_url") or "").strip()
    eqp = str(media.get("encrypt_query_param") or "").strip()
    if not full_url and not eqp:
        raise ValueError("图片缺少 full_url / encrypt_query_param")
    url = full_url or build_cdn_download_url(eqp, cdn_base_url)
    blob = _fetch_bytes(url)

    aeskey = str(image_item.get("aeskey") or "").strip() or None
    aes_b64 = str(media.get("aes_key") or "").strip() or None
    if not aeskey and not aes_b64:
        # 明文 CDN
        return blob
    key = parse_aes_key(aeskey_hex=aeskey, aes_key_b64=aes_b64)
    return decrypt_aes_ecb(blob, key)


def extract_inbound_images(msg: dict[str, Any]) -> list[dict[str, Any]]:
    """从 getupdates 消息抽出 image_item 列表。"""
    items = msg.get("item_list") or msg.get("items") or []
    if not isinstance(items, list):
        return []
    out: list[dict[str, Any]] = []
    for it in items:
        if not isinstance(it, dict):
            continue
        typ = it.get("type")
        img = it.get("image_item")
        if typ == MessageItemType_IMAGE or isinstance(img, dict):
            if isinstance(img, dict):
                out.append(img)
    return out


def sniff_mime(data: bytes) -> str:
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif"
    return "image/jpeg"
