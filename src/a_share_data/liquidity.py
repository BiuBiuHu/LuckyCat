"""央行公开市场 / 短端资金门控事实（可追溯公开源）。

数据：
- 中国人民银行「公开市场业务交易公告」页面（OMO 逆回购操作量与链接）
- 中国货币网风格回购定盘利率序列（AkShare `interest_rate_repo_hist_cm`：FDR007/FR007）
- （可选）东方财富财经早餐中对 MLF 的转述（带来源链接；解析失败则记 gaps）

灯色规则（保守；禁止无数据标绿）：
- 数据严重不足 → `数据不足`
- 红：隔夜 OMO 净回笼幅度大，或 FDR007 相对近端中枢明显飙升，或「OMO 净回笼 + 短端上行」共振
- 黄：单边边际偏紧（轻度净回笼或短端温和抬升）
- 绿：近端 OMO 净投放/中性且短端未飙升
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import urljoin

import httpx
import pandas as pd
from bs4 import BeautifulSoup

TZ = timezone(timedelta(hours=8))

PBOC_OMO_LIST = (
    "https://www.pbc.gov.cn/zhengcehuobisi/125207/125213/125431/125475/index.html"
)
HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; LuckyCatLiquidity/1.0)"}


def _now() -> str:
    return datetime.now(TZ).strftime("%Y-%m-%dT%H:%M:%S%z")


def _get(url: str, *, timeout: float = 30.0) -> str:
    with httpx.Client(timeout=timeout, follow_redirects=True, trust_env=False) as c:
        r = c.get(url, headers=HEADERS)
        r.raise_for_status()
        return r.text


def _parse_omo_detail(url: str) -> dict[str, Any]:
    html = _get(url)
    soup = BeautifulSoup(html, "lxml")
    text = " ".join(soup.get_text(" ", strip=True).split())
    mdate = re.search(r"(20\d{2})年(\d{1,2})月(\d{1,2})日", text)
    date = None
    if mdate:
        date = f"{mdate.group(1)}-{int(mdate.group(2)):02d}-{int(mdate.group(3)):02d}"

    ops: list[dict[str, Any]] = []
    for m in re.finditer(
        r"开展了\s*([0-9]+(?:\.[0-9]+)?)\s*亿元(.{0,24}?)(逆回购|中期借贷便利|买断式逆回购)",
        text,
    ):
        amt = float(m.group(1))
        kind = m.group(3)
        window = text[max(0, m.start() - 40) : m.end() + 40]
        tenor = "未知"
        if "隔夜" in window:
            tenor = "隔夜"
        elif "7天" in window or "7 天" in window:
            tenor = "7天"
        elif "14天" in window:
            tenor = "14天"
        ops.append({"amount_yi": amt, "instrument": kind, "tenor": tenor})

    if not ops:
        for m in re.finditer(
            r"(隔夜|7天|14天).{0,48}?([0-9]+(?:\.[0-9]+)?)\s*亿元", text
        ):
            ops.append(
                {
                    "amount_yi": float(m.group(2)),
                    "instrument": "逆回购",
                    "tenor": m.group(1),
                }
            )

    has_mlf = ("中期借贷便利" in text) or ("MLF" in text)
    return {
        "date": date,
        "url": url,
        "ops": ops,
        "has_mlf": has_mlf,
        "snippet": text[text.find("中国人民银行") : text.find("中国人民银行") + 160]
        if "中国人民银行" in text
        else text[:160],
    }


def fetch_omo_recent(*, limit: int = 12) -> dict[str, Any]:
    gaps: list[str] = []
    try:
        html = _get(PBOC_OMO_LIST)
    except Exception as e:  # noqa: BLE001
        return {
            "items": [],
            "overnight_by_date": {},
            "gaps": [f"PBOC OMO 列表失败: {e}"],
            "source": PBOC_OMO_LIST,
        }

    soup = BeautifulSoup(html, "lxml")
    links: list[tuple[str, str]] = []
    seen: set[str] = set()
    for a in soup.find_all("a", href=True):
        title = (a.get_text() or "").strip()
        if not title.startswith("公开市场业务交易公告"):
            continue
        url = urljoin(PBOC_OMO_LIST, a["href"])
        if url.rstrip("/").endswith("125475") or url in seen:
            continue
        seen.add(url)
        links.append((title, url))

    items: list[dict[str, Any]] = []
    for title, url in links[:limit]:
        try:
            detail = _parse_omo_detail(url)
            detail["title"] = title
            items.append(detail)
        except Exception as e:  # noqa: BLE001
            gaps.append(f"解析失败 {url}: {e}")

    overnight: dict[str, float] = {}
    for it in items:
        d = it.get("date")
        if not d:
            continue
        amt = sum(
            float(o["amount_yi"])
            for o in (it.get("ops") or [])
            if o.get("instrument") in ("逆回购", "买断式逆回购")
            and o.get("tenor") in ("隔夜", "未知", "7天")
        )
        # Prefer explicit overnight when present
        on = sum(
            float(o["amount_yi"])
            for o in (it.get("ops") or [])
            if o.get("tenor") == "隔夜"
        )
        overnight[d] = on if on > 0 else amt

    return {
        "items": items,
        "overnight_by_date": overnight,
        "gaps": gaps,
        "source": PBOC_OMO_LIST,
        "fetched_at": _now(),
    }


def fetch_short_rate_panel(*, lookback_days: int = 40) -> dict[str, Any]:
    gaps: list[str] = []
    try:
        import akshare as ak

        end = datetime.now(TZ).strftime("%Y%m%d")
        start = (datetime.now(TZ) - timedelta(days=lookback_days)).strftime("%Y%m%d")
        df = ak.interest_rate_repo_hist_cm(start_date=start, end_date=end)
    except Exception as e:  # noqa: BLE001
        return {
            "latest": None,
            "median_fdr007": None,
            "gaps": [f"interest_rate_repo_hist_cm 失败: {e}"],
            "source": "akshare.interest_rate_repo_hist_cm",
        }

    if df is None or getattr(df, "empty", True):
        return {
            "latest": None,
            "median_fdr007": None,
            "gaps": ["回购利率空表"],
            "source": "akshare.interest_rate_repo_hist_cm",
        }

    df = df.copy()
    df["date"] = pd.to_datetime(df["date"], errors="coerce")
    df = df.dropna(subset=["date"]).sort_values("date")
    col = "FDR007" if "FDR007" in df.columns else ("FR007" if "FR007" in df.columns else None)
    if not col:
        gaps.append("无 FDR007/FR007 列")
        return {
            "latest": None,
            "median_fdr007": None,
            "gaps": gaps,
            "source": "akshare.interest_rate_repo_hist_cm",
        }

    series = pd.to_numeric(df[col], errors="coerce").dropna()
    latest_row = df.iloc[-1]
    latest = {
        "date": str(latest_row["date"].date()),
        "FDR007": float(latest_row[col]) if pd.notna(latest_row[col]) else None,
        "FR007": float(latest_row["FR007"]) if "FR007" in df.columns and pd.notna(latest_row.get("FR007")) else None,
    }
    med = float(series.tail(20).median()) if len(series) else None
    return {
        "latest": latest,
        "median_fdr007": med,
        "column": col,
        "gaps": gaps,
        "source": "akshare.interest_rate_repo_hist_cm",
        "fetched_at": _now(),
    }


def fetch_mlf_mentions(*, limit: int = 8) -> dict[str, Any]:
    """从财经早餐转述中抽取近期 MLF 提及（次级证据，必须保留链接）。"""
    gaps: list[str] = []
    items: list[dict[str, Any]] = []
    try:
        import akshare as ak

        df = ak.stock_news_cjzc_em()
    except Exception as e:  # noqa: BLE001
        return {
            "items": [],
            "gaps": [f"stock_news_cjzc_em 失败: {e}"],
            "source": "akshare.stock_news_cjzc_em",
        }

    if df is None or getattr(df, "empty", True):
        return {
            "items": [],
            "gaps": ["财经早餐空表"],
            "source": "akshare.stock_news_cjzc_em",
        }

    for _, row in df.iterrows():
        title = str(row.get("标题") or "")
        summary = str(row.get("摘要") or "")
        url = str(row.get("链接") or "")
        blob = title + " " + summary
        if not any(k in blob for k in ("MLF", "中期借贷便利")):
            continue
        # crude net direction keywords
        direction = "未知"
        if any(k in blob for k in ("净回笼", "缩量续作", "减量续作")):
            direction = "偏紧"
        elif any(k in blob for k in ("净投放", "加量续作", "超量续作")):
            direction = "偏松"
        amt = None
        m = re.search(r"([0-9]+(?:\.[0-9]+)?)\s*亿(?:元)?\s*MLF|MLF\s*([0-9]+(?:\.[0-9]+)?)\s*亿", blob)
        if m:
            amt = float(m.group(1) or m.group(2))
        items.append(
            {
                "title": title,
                "summary": summary[:180],
                "url": url,
                "source": "eastmoney.cjzc",
                "mlf_direction": direction,
                "mlf_amount_yi": amt,
                "published_at": str(row.get("发布时间") or ""),
            }
        )
        if len(items) >= limit:
            break

    if not items:
        gaps.append("近期早餐未见可解析 MLF 提及")
    return {
        "items": items,
        "gaps": gaps,
        "source": "akshare.stock_news_cjzc_em",
        "fetched_at": _now(),
    }


def evaluate_liquidity_gate() -> dict[str, Any]:
    """返回 gate / note / evidence / metrics；不荐股。"""
    omo = fetch_omo_recent()
    rates = fetch_short_rate_panel()
    mlf = fetch_mlf_mentions()

    evidence: list[dict[str, Any]] = []
    gaps: list[str] = []
    gaps.extend(omo.get("gaps") or [])
    gaps.extend(rates.get("gaps") or [])
    gaps.extend(mlf.get("gaps") or [])

    overnight = omo.get("overnight_by_date") or {}
    dates = sorted(overnight)
    net_yi = None
    today_yi = None
    prev_yi = None
    items_by_date = {
        it.get("date"): it for it in (omo.get("items") or []) if it.get("date")
    }
    if len(dates) >= 1:
        today = dates[-1]
        today_yi = overnight[today]
        today_url = (items_by_date.get(today) or {}).get("url") or PBOC_OMO_LIST
        evidence.append(
            {
                "type": "FACT",
                "text": f"PBOC OMO {today} 隔夜/主要逆回购操作量约 {today_yi:.0f} 亿元",
                "source": today_url,
            }
        )
    if len(dates) >= 2:
        prev = dates[-2]
        prev_yi = overnight[prev]
        net_yi = today_yi - prev_yi  # 隔夜续作近似净投放
        evidence.append(
            {
                "type": "FACT",
                "text": f"相对前一交易日操作量的近似净投放 {net_yi:+.0f} 亿元（今日 {today_yi:.0f} − 前日 {prev_yi:.0f}）",
                "source": PBOC_OMO_LIST,
            }
        )

    latest_rate = (rates.get("latest") or {}) if isinstance(rates.get("latest"), dict) else {}
    fdr = latest_rate.get("FDR007")
    med = rates.get("median_fdr007")
    rate_gap_bp = None
    if fdr is not None and med is not None:
        rate_gap_bp = (float(fdr) - float(med)) * 100
        evidence.append(
            {
                "type": "FACT",
                "text": f"{rates.get('column') or 'FDR007'}={fdr:.4g}%（{latest_rate.get('date')}），近20日中枢≈{med:.4g}% ，偏离约 {rate_gap_bp:+.1f}bp",
                "source": rates.get("source") or "akshare.interest_rate_repo_hist_cm",
            }
        )

    mlf_bias = 0
    for it in mlf.get("items") or []:
        evidence.append(
            {
                "type": "FACT",
                "text": f"MLF转述：{it.get('title')}｜倾向={it.get('mlf_direction')}｜量={it.get('mlf_amount_yi')}",
                "source": it.get("url") or it.get("source"),
            }
        )
        if it.get("mlf_direction") == "偏紧":
            mlf_bias -= 1
        elif it.get("mlf_direction") == "偏松":
            mlf_bias += 1
        break  # 只用最近一条转述，避免噪声

    have_omo = net_yi is not None or today_yi is not None
    have_rate = rate_gap_bp is not None
    if not have_omo and not have_rate:
        return {
            "liquidity_gate": "数据不足",
            "gate_note": "未能取得可追溯的 OMO/短端利率事实，不默认绿灯",
            "evidence": evidence,
            "gaps": gaps or ["OMO 与短端利率均不可用"],
            "metrics": {},
            "fetched_at": _now(),
        }

    score = 0  # +松 / -紧
    notes: list[str] = []

    if net_yi is not None:
        if net_yi <= -2000:
            score -= 2
            notes.append(f"OMO近似大幅净回笼 {net_yi:.0f}亿")
        elif net_yi <= -500:
            score -= 1
            notes.append(f"OMO近似净回笼 {net_yi:.0f}亿")
        elif net_yi >= 2000:
            score += 1
            notes.append(f"OMO近似净投放 {net_yi:.0f}亿")
        else:
            notes.append(f"OMO近似净投放中性 {net_yi:.0f}亿")

    if rate_gap_bp is not None:
        if rate_gap_bp >= 50:
            score -= 2
            notes.append(f"短端利率较中枢飙升 {rate_gap_bp:.0f}bp")
        elif rate_gap_bp >= 20:
            score -= 1
            notes.append(f"短端利率较中枢偏高 {rate_gap_bp:.0f}bp")
        elif rate_gap_bp <= -20:
            score += 1
            notes.append(f"短端利率较中枢偏低 {rate_gap_bp:.0f}bp")

    score += max(-1, min(1, mlf_bias))
    if mlf_bias:
        notes.append(f"MLF转述偏向 {mlf_bias:+d}")

    if score <= -2:
        gate = "红"
    elif score <= -1:
        gate = "黄"
    else:
        # 有关键事实且未偏紧 → 绿；若只有单薄事实仍可绿但 note 标明
        gate = "绿"

    note = "；".join(notes) if notes else "基于公开 OMO/短端利率事实"
    note += "｜红灯压买入/加仓，不压卖出/减仓"

    return {
        "liquidity_gate": gate,
        "gate_note": note,
        "evidence": evidence,
        "gaps": gaps,
        "metrics": {
            "omo_today_yi": today_yi,
            "omo_prev_yi": prev_yi,
            "omo_net_yi": net_yi,
            "fdr007": fdr,
            "fdr007_median20": med,
            "fdr007_gap_bp": rate_gap_bp,
            "mlf_bias": mlf_bias,
            "score": score,
        },
        "sources": {
            "omo": omo.get("source"),
            "rates": rates.get("source"),
            "mlf": mlf.get("source"),
        },
        "fetched_at": _now(),
    }
