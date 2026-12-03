"""
AkShare 行情拉取。

策略：
- A 股现价优先 stock_zh_a_spot_sina（避免东财 push2 全市场限流）
- ETF 日线用 fund_etf_hist_em（取最近收盘）
- 失败写入 error，不抛崩整批（调用方可降级用截图价）

用法：
  python -m a_share_data.refresh_quotes
"""

from __future__ import annotations

import time
from datetime import datetime, timezone, timedelta
from typing import Any

TZ = timezone(timedelta(hours=8))


def _ak():
    """惰性导入 akshare，避免仅测 realtime/落盘路径时强依赖。"""
    import akshare as ak

    return ak


def _now_shanghai_iso() -> str:
    return datetime.now(TZ).strftime("%Y-%m-%dT%H:%M:%S%z")


def _plain_code(code: str) -> str:
    return code.split(".")[0]


def _sina_symbol(code: str) -> str:
    plain = _plain_code(code)
    if code.endswith(".SH") or plain.startswith(("5", "6", "9")):
        return f"sh{plain}"
    return f"sz{plain}"


def _is_etf(code: str) -> bool:
    plain = _plain_code(code)
    return plain.startswith(("51", "56", "58", "15", "16"))


def fetch_stock_spot_sina(codes: list[str]) -> dict[str, dict[str, Any]]:
    """一次拉取新浪 A 股现价，按纯数字代码索引。"""
    ak = _ak()
    df = ak.stock_zh_a_spot_sina()
    want = {_sina_symbol(c): c for c in codes if not _is_etf(c)}
    out: dict[str, dict[str, Any]] = {}
    for _, row in df.iterrows():
        sym = str(row["代码"])
        if sym not in want:
            continue
        original = want[sym]
        out[original] = {
            "code": original,
            "name": row["名称"],
            "last": float(row["最新价"]),
            "chg_pct": float(row["涨跌幅"]),
            "chg": float(row["涨跌额"]),
            "prev_close": float(row["昨收"]),
            "open": float(row["今开"]),
            "high": float(row["最高"]),
            "low": float(row["最低"]),
            "source": "akshare.stock_zh_a_spot_sina",
            "vendor_ts": str(row.get("时间戳", "")),
        }
    return out


def fetch_etf_last_close(code: str, retries: int = 2) -> dict[str, Any]:
    """ETF：优先新浪日线，避免东财 push2 限流；失败再试东财日线。"""
    plain = _plain_code(code)
    sina_sym = _sina_symbol(code)
    last_err: Exception | None = None

    ak = _ak()
    try:
        df = ak.fund_etf_hist_sina(symbol=sina_sym)
        if df is None or df.empty:
            raise RuntimeError("empty sina etf hist")
        r = df.iloc[-1]
        # 列名：date open high close low volume amount ...
        close = float(r["close"])
        # 估算涨跌：相对前收
        if len(df) >= 2:
            prev = float(df.iloc[-2]["close"])
            chg = close - prev
            chg_pct = (chg / prev) * 100 if prev else 0.0
        else:
            prev, chg, chg_pct = close, 0.0, 0.0
        return {
            "code": code,
            "name": None,
            "last": close,
            "chg_pct": round(chg_pct, 3),
            "chg": round(chg, 4),
            "prev_close": prev,
            "open": float(r["open"]),
            "high": float(r["high"]),
            "low": float(r["low"]),
            "as_of_date": str(r["date"]),
            "source": "akshare.fund_etf_hist_sina",
            "note": "ETF 取新浪最近日线收盘；盘中可能滞后",
        }
    except Exception as e:  # noqa: BLE001
        last_err = e

    for i in range(retries + 1):
        try:
            end = datetime.now(TZ).strftime("%Y%m%d")
            start = (datetime.now(TZ) - timedelta(days=14)).strftime("%Y%m%d")
            df = ak.fund_etf_hist_em(
                symbol=plain, period="daily", start_date=start, end_date=end, adjust=""
            )
            if df is None or df.empty:
                raise RuntimeError("empty etf hist")
            r = df.iloc[-1]
            return {
                "code": code,
                "name": None,
                "last": float(r["收盘"]),
                "chg_pct": float(r["涨跌幅"]),
                "chg": float(r["涨跌额"]),
                "prev_close": float(r["收盘"]) - float(r["涨跌额"]),
                "open": float(r["开盘"]),
                "high": float(r["最高"]),
                "low": float(r["最低"]),
                "as_of_date": str(r["日期"]),
                "source": "akshare.fund_etf_hist_em",
                "note": "ETF 取东财最近日线收盘，非盘中推送",
            }
        except Exception as e:  # noqa: BLE001
            last_err = e
            time.sleep(2 * (i + 1))
    raise RuntimeError(f"ETF {code} fetch failed: {last_err}")


def fetch_quotes_for_codes(codes: list[str]) -> dict[str, Any]:
    """返回 {fetched_at, quotes: {code: {...}}, errors: {code: msg}}。"""
    stocks = [c for c in codes if not _is_etf(c)]
    etfs = [c for c in codes if _is_etf(c)]
    quotes: dict[str, Any] = {}
    errors: dict[str, str] = {}

    if stocks:
        try:
            quotes.update(fetch_stock_spot_sina(stocks))
            for c in stocks:
                if c not in quotes:
                    errors[c] = "not found in sina spot"
        except Exception as e:  # noqa: BLE001
            for c in stocks:
                errors[c] = f"sina spot failed: {e}"

    for c in etfs:
        try:
            quotes[c] = fetch_etf_last_close(c)
            time.sleep(1.0)
        except Exception as e:  # noqa: BLE001
            errors[c] = str(e)

    return {
        "fetched_at": _now_shanghai_iso(),
        "timezone": "Asia/Shanghai",
        "provider": "akshare",
        "quotes": quotes,
        "errors": errors,
    }


def refresh_portfolio_quotes(
    portfolio: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, Any]]:
    """
    用行情刷新持仓市值/当日盈亏等字段。
    返回 (updated_portfolio, quotes_payload)。

    交互刷新优先走轻量 realtime（腾讯/新浪批量 HTTP，ETF 也可拿盘中价）；
    缺口再回退 AkShare（个股全市场 spot / ETF 日线），对齐产品源偏好。
    """
    positions = portfolio.get("positions") or []
    codes = [str(p.get("code") or "").strip() for p in positions if p.get("code")]
    quotes: dict[str, Any] = {}
    errors: dict[str, str] = {}
    providers: list[str] = []
    fetched_at = _now_shanghai_iso()

    if codes:
        try:
            from a_share_data.realtime import fetch_realtime_quotes

            rt = fetch_realtime_quotes(codes)
            quotes.update(rt.get("quotes") or {})
            errors.update(rt.get("errors") or {})
            fetched_at = str(rt.get("fetched_at") or fetched_at)
            if rt.get("provider"):
                providers.append(str(rt["provider"]))
        except Exception as e:  # noqa: BLE001
            for c in codes:
                errors[c] = f"realtime failed: {e}"

    missing = [c for c in codes if c not in quotes]
    if missing:
        try:
            ak = fetch_quotes_for_codes(missing)
            quotes.update(ak.get("quotes") or {})
            for code, msg in (ak.get("errors") or {}).items():
                if code not in quotes:
                    errors[code] = msg
            fetched_at = str(ak.get("fetched_at") or fetched_at)
            providers.append("akshare")
        except Exception as e:  # noqa: BLE001
            for c in missing:
                errors[c] = errors.get(c) or f"akshare failed: {e}"

    # 清掉已成功代码上的错误
    for code in list(errors):
        if code in quotes:
            errors.pop(code, None)

    payload: dict[str, Any] = {
        "fetched_at": fetched_at,
        "timezone": "Asia/Shanghai",
        "provider": "+".join(dict.fromkeys(providers)) or "none",
        "quotes": quotes,
        "errors": errors,
    }

    for p in positions:
        code = str(p.get("code") or "")
        q = quotes.get(code)
        if not q:
            p["quote_error"] = errors.get(code, "missing")
            continue
        last = float(q["last"])
        cost = float(p.get("cost") or 0)
        shares = float(p.get("shares") or 0)
        p["last"] = last
        p["market_value"] = round(last * shares, 2)
        p["day_pnl_pct"] = float(q.get("chg_pct") or 0)
        # 近似：用涨跌幅反推当日盈亏额
        if q.get("chg_pct") is not None and last:
            prev = float(q.get("prev_close") or (last / (1 + float(q["chg_pct"]) / 100)))
            p["day_pnl"] = round((last - prev) * shares, 2)
        if cost:
            p["pnl_pct_vs_cost"] = round((last / cost - 1) * 100, 2)
        p["quote_source"] = q.get("source")
        p.pop("quote_error", None)

    portfolio["quotes_fetched_at"] = payload["fetched_at"]
    portfolio["quote_provider"] = payload["provider"]
    return portfolio, payload
