"""本地持仓看板：实时轮询缓存 + 手动/定时拉行情。"""

from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, urlparse

from .portfolio_view import refresh_and_persist, snapshot

INDEX_HTML = r"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>LuckyCat · 持仓看板</title>
<link rel="preconnect" href="https://fonts.googleapis.com" />
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin />
<link href="https://fonts.googleapis.com/css2?family=DM+Sans:ital,opsz,wght@0,9..40,400;0,9..40,500;0,9..40,600;0,9..40,700;1,9..40,400&family=Fraunces:opsz,wght@9..144,500;9..144,650&display=swap" rel="stylesheet" />
<style>
  :root {
    --ink: #14201c;
    --muted: #5b6b64;
    --line: rgba(20, 32, 28, 0.10);
    --paper: #f3f6f2;
    --panel: rgba(255,255,255,0.72);
    --good: #0f7a4c;
    --bad: #b42318;
    --accent: #0e6b5c;
    --accent-soft: #d7eee7;
    --shadow: 0 18px 50px rgba(20, 32, 28, 0.08);
  }
  * { box-sizing: border-box; }
  html, body { margin: 0; min-height: 100%; }
  body {
    font-family: "DM Sans", system-ui, sans-serif;
    color: var(--ink);
    background:
      radial-gradient(1200px 600px at 10% -10%, #d9efe6 0%, transparent 55%),
      radial-gradient(900px 500px at 100% 0%, #e8f0d8 0%, transparent 50%),
      linear-gradient(180deg, #eef3eb 0%, #f7f8f5 42%, #f3f6f2 100%);
    background-attachment: fixed;
  }
  body::before {
    content: "";
    position: fixed; inset: 0; pointer-events: none; opacity: 0.35;
    background-image: url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='120' height='120'%3E%3Cpath d='M0 60h120M60 0v120' stroke='%2314201c' stroke-opacity='0.04'/%3E%3C/svg%3E");
  }
  .wrap { position: relative; max-width: 1100px; margin: 0 auto; padding: 28px 20px 64px; }
  .brand {
    font-family: "Fraunces", Georgia, serif;
    font-weight: 650;
    font-size: clamp(2.1rem, 5vw, 3.2rem);
    letter-spacing: -0.03em;
    margin: 0 0 6px;
    opacity: 0; transform: translateY(10px);
    animation: rise 0.7s ease forwards;
  }
  .sub {
    color: var(--muted); margin: 0 0 22px; max-width: 40rem; line-height: 1.5;
    opacity: 0; animation: rise 0.7s ease 0.08s forwards;
  }
  .toolbar {
    display: flex; flex-wrap: wrap; gap: 10px; align-items: center;
    margin-bottom: 18px;
    opacity: 0; animation: rise 0.7s ease 0.14s forwards;
  }
  .btn {
    appearance: none; border: 1px solid var(--line); background: #fff;
    color: var(--ink); border-radius: 10px; padding: 10px 14px;
    font: 600 0.92rem "DM Sans", sans-serif; cursor: pointer;
    transition: transform 0.15s ease, background 0.15s ease, border-color 0.15s ease;
  }
  .btn:hover { transform: translateY(-1px); border-color: rgba(14,107,92,0.35); }
  .btn.primary { background: var(--accent); color: #fff; border-color: transparent; }
  .btn:disabled { opacity: 0.55; cursor: wait; transform: none; }
  .meta {
    color: var(--muted); font-size: 0.88rem; display: flex; gap: 10px; flex-wrap: wrap; align-items: center;
  }
  .dot {
    width: 8px; height: 8px; border-radius: 50%; background: var(--accent);
    display: inline-block; box-shadow: 0 0 0 0 rgba(14,107,92,0.45);
  }
  .dot.live { animation: pulse 1.8s ease infinite; }
  .dot.busy { background: #c47b16; animation: pulse 0.9s ease infinite; }
  .dot.err { background: var(--bad); animation: none; }
  .stats {
    display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 12px;
    margin-bottom: 18px;
    opacity: 0; animation: rise 0.7s ease 0.2s forwards;
  }
  @media (max-width: 820px) { .stats { grid-template-columns: repeat(2, minmax(0, 1fr)); } }
  .stat {
    background: var(--panel); backdrop-filter: blur(8px);
    border: 1px solid var(--line); border-radius: 16px; padding: 16px 18px;
    box-shadow: var(--shadow);
  }
  .stat .label { color: var(--muted); font-size: 0.78rem; letter-spacing: 0.04em; text-transform: uppercase; }
  .stat .value {
    font-family: "Fraunces", Georgia, serif; font-size: 1.55rem; margin-top: 6px;
    font-variant-numeric: tabular-nums;
  }
  .panel {
    background: var(--panel); backdrop-filter: blur(8px);
    border: 1px solid var(--line); border-radius: 18px; overflow: hidden;
    box-shadow: var(--shadow);
    opacity: 0; animation: rise 0.7s ease 0.26s forwards;
  }
  table { width: 100%; border-collapse: collapse; }
  th, td { padding: 14px 16px; text-align: left; border-bottom: 1px solid var(--line); font-variant-numeric: tabular-nums; }
  th { font-size: 0.75rem; letter-spacing: 0.05em; text-transform: uppercase; color: var(--muted); background: rgba(255,255,255,0.5); }
  tr { transition: background 0.2s ease; }
  tbody tr:hover { background: rgba(215,238,231,0.45); }
  tbody tr.enter { animation: rowIn 0.45s ease both; }
  .name { font-weight: 600; }
  .code { color: var(--muted); font-size: 0.85rem; }
  .up { color: var(--bad); }   /* A股习惯：红涨 */
  .down { color: var(--good); } /* 绿跌 */
  .flat { color: var(--muted); }
  .foot {
    margin-top: 16px; color: var(--muted); font-size: 0.82rem; line-height: 1.5;
  }
  .errbox {
    margin: 0 0 14px; padding: 12px 14px; border-radius: 12px;
    background: #fdeceb; color: #7a1c14; border: 1px solid #f3c0ba;
    display: none;
  }
  @keyframes rise {
    to { opacity: 1; transform: none; }
  }
  @keyframes rowIn {
    from { opacity: 0; transform: translateY(6px); }
    to { opacity: 1; transform: none; }
  }
  @keyframes pulse {
    0% { box-shadow: 0 0 0 0 rgba(14,107,92,0.45); }
    70% { box-shadow: 0 0 0 10px rgba(14,107,92,0); }
    100% { box-shadow: 0 0 0 0 rgba(14,107,92,0); }
  }
</style>
</head>
<body>
  <div class="wrap">
    <h1 class="brand">LuckyCat</h1>
    <p class="sub">持仓看板 · 自动刷新行情缓存，盘中可手动拉新浪现价。研究信号 ≠ 投资建议。</p>
    <div class="toolbar">
      <button class="btn primary" id="btnRefresh" type="button">刷新行情</button>
      <button class="btn" id="btnReload" type="button">重载本地</button>
      <div class="meta">
        <span class="dot live" id="statusDot"></span>
        <span id="statusText">连接中…</span>
        <span id="fetchedAt"></span>
      </div>
    </div>
    <div class="errbox" id="errBox"></div>
    <div class="stats" id="stats"></div>
    <div class="panel">
      <table>
        <thead>
          <tr>
            <th>名称 / 代码</th>
            <th>现价</th>
            <th>持仓</th>
            <th>市值</th>
            <th>当日</th>
            <th>相对成本</th>
            <th>权重</th>
          </tr>
        </thead>
        <tbody id="tbody"></tbody>
      </table>
    </div>
    <p class="foot" id="foot"></p>
  </div>
<script>
const fmt = new Intl.NumberFormat("zh-CN", { maximumFractionDigits: 2 });
const fmtInt = new Intl.NumberFormat("zh-CN");
function money(n) {
  if (n == null || Number.isNaN(n)) return "—";
  return fmt.format(n);
}
function pct(n) {
  if (n == null || Number.isNaN(n)) return "—";
  const s = (n > 0 ? "+" : "") + fmt.format(n) + "%";
  return s;
}
function tone(n) {
  if (n == null || Number.isNaN(n) || n === 0) return "flat";
  return n > 0 ? "up" : "down";
}
function setStatus(kind, text) {
  const dot = document.getElementById("statusDot");
  dot.className = "dot " + kind;
  document.getElementById("statusText").textContent = text;
}
function render(data) {
  const t = data.totals || {};
  document.getElementById("stats").innerHTML = `
    <div class="stat"><div class="label">总市值</div><div class="value">${money(t.market_value)}</div></div>
    <div class="stat"><div class="label">总成本</div><div class="value">${money(t.cost_value)}</div></div>
    <div class="stat"><div class="label">相对成本</div><div class="value ${tone(t.pnl_vs_cost_pct)}">${pct(t.pnl_vs_cost_pct)}</div></div>
    <div class="stat"><div class="label">当日盈亏</div><div class="value ${tone(t.day_pnl)}">${money(t.day_pnl)}</div></div>
  `;
  const rows = data.positions || [];
  const tb = document.getElementById("tbody");
  tb.innerHTML = rows.map((p, i) => `
    <tr class="enter" style="animation-delay:${i * 40}ms">
      <td><div class="name">${p.name || ""}</div><div class="code">${p.code || ""}</div></td>
      <td>${money(p.last)}</td>
      <td>${fmtInt.format(p.shares || 0)} 股</td>
      <td>${money(p.market_value)}</td>
      <td class="${tone(p.day_pnl_pct)}">${pct(p.day_pnl_pct)}<div class="code">${money(p.day_pnl)}</div></td>
      <td class="${tone(p.pnl_pct_vs_cost)}">${pct(p.pnl_pct_vs_cost)}</td>
      <td>${p.weight_pct != null ? money(p.weight_pct) + "%" : "—"}</td>
    </tr>
  `).join("");
  const fa = data.fetched_at ? `行情时间 ${data.fetched_at}` : "尚未拉取行情";
  document.getElementById("fetchedAt").textContent = fa;
  document.getElementById("foot").textContent = data.disclaimer || "";
}
async function loadHoldings() {
  const res = await fetch("/api/holdings");
  if (!res.ok) throw new Error("读取持仓失败 " + res.status);
  const data = await res.json();
  render(data);
  return data;
}
async function loadStatus() {
  const res = await fetch("/api/status");
  if (!res.ok) return null;
  return res.json();
}
async function refreshQuotes() {
  const btn = document.getElementById("btnRefresh");
  btn.disabled = true;
  setStatus("busy", "正在拉行情（新浪全市场，可能需约 1 分钟）…");
  document.getElementById("errBox").style.display = "none";
  try {
    const res = await fetch("/api/refresh", { method: "POST" });
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || "刷新失败");
    render(data);
    setStatus("live", "行情已更新");
  } catch (e) {
    setStatus("err", String(e.message || e));
    const box = document.getElementById("errBox");
    box.style.display = "block";
    box.textContent = String(e.message || e);
  } finally {
    btn.disabled = false;
  }
}
async function tick() {
  try {
    const st = await loadStatus();
    if (st && st.refreshing) {
      setStatus("busy", "后台刷新中…");
      document.getElementById("btnRefresh").disabled = true;
    } else {
      document.getElementById("btnRefresh").disabled = false;
      await loadHoldings();
      if (!document.getElementById("statusText").textContent.includes("已更新")) {
        setStatus("live", "已同步本地持仓");
      }
    }
  } catch (e) {
    setStatus("err", String(e.message || e));
  }
}
document.getElementById("btnRefresh").addEventListener("click", refreshQuotes);
document.getElementById("btnReload").addEventListener("click", () => tick());
tick();
setInterval(tick, 5000);
</script>
</body>
</html>
"""


_lock = threading.Lock()
_state: dict[str, Any] = {
    "refreshing": False,
    "last_error": None,
    "last_refresh_started_at": None,
    "last_refresh_finished_at": None,
}


def _json_bytes(obj: Any, status: int = 200) -> tuple[int, bytes, str]:
    body = json.dumps(obj, ensure_ascii=False, indent=2).encode("utf-8")
    return status, body, "application/json; charset=utf-8"


def _do_refresh() -> None:
    with _lock:
        if _state["refreshing"]:
            return
        _state["refreshing"] = True
        _state["last_error"] = None
        _state["last_refresh_started_at"] = time.time()
    try:
        refresh_and_persist()
        with _lock:
            _state["last_refresh_finished_at"] = time.time()
    except Exception as e:  # noqa: BLE001
        with _lock:
            _state["last_error"] = str(e)
    finally:
        with _lock:
            _state["refreshing"] = False


class HoldingsHandler(BaseHTTPRequestHandler):
    server_version = "LuckyCatHoldings/0.1"

    def log_message(self, fmt: str, *args: Any) -> None:  # quieter
        sys_stderr = __import__("sys").stderr
        sys_stderr.write("%s - %s\n" % (self.address_string(), fmt % args))

    def _send(self, status: int, body: bytes, content_type: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(body)

    def do_OPTIONS(self) -> None:  # noqa: N802
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()

    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        path = parsed.path.rstrip("/") or "/"
        if path == "/":
            body = INDEX_HTML.encode("utf-8")
            self._send(200, body, "text/html; charset=utf-8")
            return
        if path == "/api/holdings":
            try:
                status, body, ctype = _json_bytes(snapshot())
            except Exception as e:  # noqa: BLE001
                status, body, ctype = _json_bytes({"error": str(e)}, 500)
            self._send(status, body, ctype)
            return
        if path == "/api/status":
            with _lock:
                st = dict(_state)
            try:
                snap = snapshot()
                st["fetched_at"] = snap.get("fetched_at")
            except Exception as e:  # noqa: BLE001
                st["snapshot_error"] = str(e)
            status, body, ctype = _json_bytes(st)
            self._send(status, body, ctype)
            return
        self._send(404, b'{"error":"not found"}', "application/json")

    def do_POST(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        path = parsed.path.rstrip("/") or "/"
        qs = parse_qs(parsed.query)
        async_mode = qs.get("async", ["0"])[0] in {"1", "true", "yes"}
        if path != "/api/refresh":
            self._send(404, b'{"error":"not found"}', "application/json")
            return
        if async_mode:
            threading.Thread(target=_do_refresh, daemon=True).start()
            status, body, ctype = _json_bytes({"ok": True, "refreshing": True})
            self._send(status, body, ctype)
            return
        # 同步：按钮等待完成（前端已提示可能约 1 分钟）
        with _lock:
            if _state["refreshing"]:
                status, body, ctype = _json_bytes(
                    {"error": "已有刷新在进行中"}, 409
                )
                self._send(status, body, ctype)
                return
        try:
            with _lock:
                _state["refreshing"] = True
                _state["last_error"] = None
                _state["last_refresh_started_at"] = time.time()
            data = refresh_and_persist()
            with _lock:
                _state["last_refresh_finished_at"] = time.time()
            status, body, ctype = _json_bytes(data)
            self._send(status, body, ctype)
        except Exception as e:  # noqa: BLE001
            with _lock:
                _state["last_error"] = str(e)
            status, body, ctype = _json_bytes({"error": str(e)}, 500)
            self._send(status, body, ctype)
        finally:
            with _lock:
                _state["refreshing"] = False


def serve(host: str = "127.0.0.1", port: int = 8765, open_browser: bool = False) -> None:
    httpd = ThreadingHTTPServer((host, port), HoldingsHandler)
    url = f"http://{host}:{port}/"
    print(f"LuckyCat 持仓看板: {url}", flush=True)
    print("Ctrl+C 停止。页面每 5 秒重载本地持仓；点「刷新行情」拉新浪现价。", flush=True)
    if open_browser:
        try:
            import webbrowser

            webbrowser.open(url)
        except Exception:  # noqa: BLE001
            pass
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止", flush=True)
    finally:
        httpd.server_close()
