"""盘中实时报价（轻量 HTTP，一次请求多只标的）。

日更用的 `quotes.fetch_quotes_for_codes` 走新浪全市场 spot（慢）+ ETF 日线（盘中滞后），
不适合每 5 分钟的盯盘。这里直接读腾讯行情（含量比、涨跌停价），失败的代码回退新浪 hq。
两个源都是公开接口、分钟级延迟，不承诺逐笔实时。
"""

from __future__ import annotations

import re
import urllib.request
from datetime import datetime, timedelta, timezone
from typing import Any

TZ = timezone(timedelta(hours=8))

TENCENT_URL = "https://qt.gtimg.cn/q="
SINA_URL = "https://hq.sinajs.cn/list="
_UA = "Mozilla/5.0 (compatible; LuckyCatWatch/1.0)"


def _now_iso() -> str:
    return datetime.now(TZ).strftime("%Y-%m-%dT%H:%M:%S%z")


def plain_code(code: str) -> str:
    return str(code).split(".")[0]


def vendor_symbol(code: str) -> str:
    """002625.SZ → sz002625；600000.SH → sh600000；430047.BJ → bj430047。"""
    code = str(code).strip()
    plain = plain_code(code)
    suffix = code.rsplit(".", 1)[1].upper() if "." in code else ""
    if suffix in ("SH", "SZ", "BJ"):
        return f"{suffix.lower()}{plain}"
    if plain.startswith(("5", "6", "9")):
        return f"sh{plain}"
    if plain.startswith(("4", "8")):
        return f"bj{plain}"
    return f"sz{plain}"


def limit_pct(code: str, name: str | None = None) -> float:
    """涨跌停幅度（%）的近似：ST 5，创业板/科创板 20，北交所 30，其余 10。"""
    plain = plain_code(code)
    if name and "ST" in str(name).upper():
        return 5.0
    if plain.startswith(("300", "301", "688", "689")):
        return 20.0
    if str(code).upper().endswith(".BJ") or plain.startswith(("43", "83", "87", "92")):
        return 30.0
    return 10.0


def _f(value: Any) -> float | None:
    try:
        if value is None or value == "":
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


def _http_get(url: str, *, timeout: float, referer: str | None = None) -> str:
    headers = {"User-Agent": _UA}
    if referer:
        headers["Referer"] = referer
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("gbk", errors="replace")


def _fmt_ts(raw: str) -> str | None:
    raw = (raw or "").strip()
    if len(raw) >= 14 and raw[:14].isdigit():
        return (
            f"{raw[0:4]}-{raw[4:6]}-{raw[6:8]}T{raw[8:10]}:{raw[10:12]}:{raw[12:14]}+0800"
        )
    return None


def parse_tencent(text: str) -> dict[str, dict[str, Any]]:
    """解析 qt.gtimg.cn 返回，按厂商代码（sz002625）索引。"""
    out: dict[str, dict[str, Any]] = {}
    for m in re.finditer(r'v_([a-z]{2}\d{6})="([^"]*)"', text):
        sym, body = m.group(1), m.group(2)
        parts = body.split("~")
        if len(parts) < 40:
            continue
        last = _f(parts[3])
        prev_close = _f(parts[4])
        if not last or last <= 0 or not prev_close:
            continue
        limit_up = _f(parts[47]) if len(parts) > 48 else None
        limit_down = _f(parts[48]) if len(parts) > 48 else None
        volume_ratio = _f(parts[49]) if len(parts) > 49 else None
        out[sym] = {
            "name": parts[1].strip(),
            "last": last,
            "prev_close": prev_close,
            "open": _f(parts[5]),
            "high": _f(parts[33]),
            "low": _f(parts[34]),
            "chg": _f(parts[31]),
            "chg_pct": _f(parts[32]),
            "volume_lots": _f(parts[36]),
            "amount_wan": _f(parts[37]),
            "turnover_pct": _f(parts[38]),
            "limit_up": limit_up if limit_up and limit_up > 0 else None,
            "limit_down": limit_down if limit_down and limit_down > 0 else None,
            "volume_ratio": volume_ratio if volume_ratio and volume_ratio > 0 else None,
            "quote_time": _fmt_ts(parts[30]),
            "source": "qt.gtimg.cn",
        }
    return out


def parse_sina(text: str) -> dict[str, dict[str, Any]]:
    """解析 hq.sinajs.cn 返回；无量比与涨跌停价（由调用方估算或跳过）。"""
    out: dict[str, dict[str, Any]] = {}
    for m in re.finditer(r'hq_str_([a-z]{2}\d{6})="([^"]*)"', text):
        sym, body = m.group(1), m.group(2)
        parts = body.split(",")
        if len(parts) < 32:
            continue
        last = _f(parts[3])
        prev_close = _f(parts[2])
        if not last or last <= 0 or not prev_close:
            continue
        chg = last - prev_close
        quote_time = None
        if parts[30] and parts[31]:
            quote_time = f"{parts[30]}T{parts[31]}+0800"
        volume = _f(parts[8])
        amount = _f(parts[9])
        out[sym] = {
            "name": parts[0].strip(),
            "last": last,
            "prev_close": prev_close,
            "open": _f(parts[1]),
            "high": _f(parts[4]),
            "low": _f(parts[5]),
            "chg": round(chg, 4),
            "chg_pct": round(chg / prev_close * 100, 2),
            "volume_lots": round(volume / 100, 0) if volume is not None else None,
            "amount_wan": round(amount / 10000, 2) if amount is not None else None,
            "turnover_pct": None,
            "limit_up": None,
            "limit_down": None,
            "volume_ratio": None,
            "quote_time": quote_time,
            "source": "hq.sinajs.cn",
        }
    return out


def fetch_realtime_quotes(codes: list[str], *, timeout: float = 8.0) -> dict[str, Any]:
    """返回 {fetched_at, provider, quotes: {code: {...}}, errors: {code: msg}}。不抛异常。"""
    codes = list(dict.fromkeys(str(c).strip() for c in codes if str(c).strip()))
    sym_of = {c: vendor_symbol(c) for c in codes}
    quotes: dict[str, dict[str, Any]] = {}
    errors: dict[str, str] = {}
    if not codes:
        return {
            "fetched_at": _now_iso(),
            "provider": "tencent+sina",
            "quotes": quotes,
            "errors": errors,
        }

    primary_err = ""
    try:
        text = _http_get(TENCENT_URL + ",".join(sym_of.values()), timeout=timeout)
        parsed = parse_tencent(text)
        for code, sym in sym_of.items():
            if sym in parsed:
                quotes[code] = {"code": code, **parsed[sym]}
    except Exception as e:  # noqa: BLE001
        primary_err = f"tencent: {type(e).__name__}"

    missing = [c for c in codes if c not in quotes]
    fallback_err = ""
    if missing:
        try:
            text = _http_get(
                SINA_URL + ",".join(sym_of[c] for c in missing),
                timeout=timeout,
                referer="https://finance.sina.com.cn",
            )
            parsed = parse_sina(text)
            for code in missing:
                sym = sym_of[code]
                if sym in parsed:
                    quotes[code] = {"code": code, **parsed[sym]}
        except Exception as e:  # noqa: BLE001
            fallback_err = f"sina: {type(e).__name__}"

    for code in codes:
        if code not in quotes:
            reason = "；".join(x for x in (primary_err, fallback_err) if x)
            errors[code] = reason or "无有效报价（停牌、未开盘或代码不存在）"

    return {
        "fetched_at": _now_iso(),
        "provider": "tencent+sina",
        "quotes": quotes,
        "errors": errors,
    }
