"""本地持仓看板：HTTP + WebSocket 推送。

说明：
- UI 通道用 WebSocket 推送持仓快照 / 刷新状态（比轮询更实时）。
- 行情数据源仍是 AkShare 新浪现货批量拉取，不是券商 tick 流；
  刷新完成后通过 WS 立刻推给所有打开的页面。
"""

from __future__ import annotations

import base64
import hashlib
import json
import struct
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, urlparse

from .paths import PORTFOLIO
from .portfolio_view import refresh_and_persist, snapshot

WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"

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
    --panel: rgba(255,255,255,0.72);
    --good: #0f7a4c;
    --bad: #b42318;
    --accent: #0e6b5c;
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
    color: var(--muted); margin: 0 0 22px; max-width: 42rem; line-height: 1.5;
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
  tbody tr:hover { background: rgba(215,238,231,0.45); }
  tbody tr.enter { animation: rowIn 0.45s ease both; }
  tbody tr.flash td { animation: flash 0.7s ease; }
  .name { font-weight: 600; }
  .code { color: var(--muted); font-size: 0.85rem; }
  .up { color: var(--bad); }
  .down { color: var(--good); }
  .flat { color: var(--muted); }
  .foot { margin-top: 16px; color: var(--muted); font-size: 0.82rem; line-height: 1.5; }
  .errbox {
    margin: 0 0 14px; padding: 12px 14px; border-radius: 12px;
    background: #fdeceb; color: #7a1c14; border: 1px solid #f3c0ba;
    display: none;
  }
  @keyframes rise { to { opacity: 1; transform: none; } }
  @keyframes rowIn {
    from { opacity: 0; transform: translateY(6px); }
    to { opacity: 1; transform: none; }
  }
  @keyframes flash {
    0% { background: rgba(215,238,231,0.9); }
    100% { background: transparent; }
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
    <p class="sub">持仓看板 · WebSocket 推送本地快照；行情仍为新浪现价批量刷新（非券商 tick）。研究信号 ≠ 投资建议。</p>
    <div class="toolbar">
      <button class="btn primary" id="btnRefresh" type="button">刷新行情</button>
      <button class="btn" id="btnReload" type="button">重载本地</button>
      <div class="meta">
        <span class="dot live" id="statusDot"></span>
        <span id="statusText">连接中…</span>
        <span id="transport"></span>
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
let ws = null;
let pollTimer = null;
let lastJson = "";

function money(n) {
  if (n == null || Number.isNaN(n)) return "—";
  return fmt.format(n);
}
function pct(n) {
  if (n == null || Number.isNaN(n)) return "—";
  return (n > 0 ? "+" : "") + fmt.format(n) + "%";
}
function tone(n) {
  if (n == null || Number.isNaN(n) || n === 0) return "flat";
  return n > 0 ? "up" : "down";
}
function setStatus(kind, text) {
  document.getElementById("statusDot").className = "dot " + kind;
  document.getElementById("statusText").textContent = text;
}
function render(data, flash) {
  const raw = JSON.stringify(data);
  const changed = raw !== lastJson;
  lastJson = raw;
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
    <tr class="enter${flash && changed ? " flash" : ""}" style="animation-delay:${i * 40}ms">
      <td><div class="name">${p.name || ""}</div><div class="code">${p.code || ""}</div></td>
      <td>${money(p.last)}</td>
      <td>${fmtInt.format(p.shares || 0)} 股</td>
      <td>${money(p.market_value)}</td>
      <td class="${tone(p.day_pnl_pct)}">${pct(p.day_pnl_pct)}<div class="code">${money(p.day_pnl)}</div></td>
      <td class="${tone(p.pnl_pct_vs_cost)}">${pct(p.pnl_pct_vs_cost)}</td>
      <td>${p.weight_pct != null ? money(p.weight_pct) + "%" : "—"}</td>
    </tr>
  `).join("");
  document.getElementById("fetchedAt").textContent = data.fetched_at
    ? `行情时间 ${data.fetched_at}` : "尚未拉取行情";
  document.getElementById("foot").textContent = data.disclaimer || "";
}
function applyStatus(st) {
  const btn = document.getElementById("btnRefresh");
  if (st.refreshing) {
    btn.disabled = true;
    setStatus("busy", "后台刷新行情中…");
  } else {
    btn.disabled = false;
    if (st.last_error) {
      setStatus("err", "刷新失败");
      const box = document.getElementById("errBox");
      box.style.display = "block";
      box.textContent = st.last_error;
    }
  }
}
function handleMessage(msg) {
  if (!msg || !msg.type) return;
  if (msg.type === "holdings") {
    render(msg.data, true);
    if (!msg.data || !document.getElementById("btnRefresh").disabled) {
      setStatus("live", "WebSocket 已推送");
    }
    document.getElementById("errBox").style.display = "none";
  } else if (msg.type === "status") {
    applyStatus(msg.data || {});
  } else if (msg.type === "error") {
    setStatus("err", msg.message || "错误");
    const box = document.getElementById("errBox");
    box.style.display = "block";
    box.textContent = msg.message || "错误";
  } else if (msg.type === "pong") {
    /* ignore */
  }
}
async function loadHoldingsHttp() {
  const res = await fetch("/api/holdings");
  if (!res.ok) throw new Error("读取持仓失败 " + res.status);
  const data = await res.json();
  render(data, true);
  return data;
}
function startPollFallback() {
  if (pollTimer) return;
  document.getElementById("transport").textContent = "HTTP 轮询";
  const tick = async () => {
    try {
      await loadHoldingsHttp();
      setStatus("live", "已同步本地持仓");
    } catch (e) {
      setStatus("err", String(e.message || e));
    }
  };
  tick();
  pollTimer = setInterval(tick, 5000);
}
function stopPollFallback() {
  if (pollTimer) {
    clearInterval(pollTimer);
    pollTimer = null;
  }
}
function connectWs() {
  const proto = location.protocol === "https:" ? "wss" : "ws";
  const url = `${proto}://${location.host}/ws`;
  ws = new WebSocket(url);
  ws.onopen = () => {
    stopPollFallback();
    document.getElementById("transport").textContent = "WebSocket";
    setStatus("live", "WebSocket 已连接");
    ws.send(JSON.stringify({ op: "subscribe" }));
  };
  ws.onmessage = (ev) => {
    try { handleMessage(JSON.parse(ev.data)); }
    catch (e) { console.warn(e); }
  };
  ws.onclose = () => {
    setStatus("busy", "WebSocket 断开，回退轮询…");
    startPollFallback();
    setTimeout(connectWs, 2000);
  };
  ws.onerror = () => {
    try { ws.close(); } catch (_) {}
  };
}
function refreshQuotes() {
  const btn = document.getElementById("btnRefresh");
  btn.disabled = true;
  setStatus("busy", "正在拉行情（新浪全市场，可能需约 1 分钟）…");
  document.getElementById("errBox").style.display = "none";
  if (ws && ws.readyState === WebSocket.OPEN) {
    ws.send(JSON.stringify({ op: "refresh" }));
    return;
  }
  fetch("/api/refresh?async=1", { method: "POST" })
    .then((r) => r.json())
    .then(() => setStatus("busy", "后台刷新行情中…"))
    .catch((e) => {
      btn.disabled = false;
      setStatus("err", String(e.message || e));
    });
}
function reloadLocal() {
  if (ws && ws.readyState === WebSocket.OPEN) {
    ws.send(JSON.stringify({ op: "snapshot" }));
    return;
  }
  loadHoldingsHttp().catch((e) => setStatus("err", String(e.message || e)));
}
document.getElementById("btnRefresh").addEventListener("click", refreshQuotes);
document.getElementById("btnReload").addEventListener("click", reloadLocal);
connectWs();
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
_clients: set["WsClient"] = set()
_clients_lock = threading.Lock()
_stop = threading.Event()


class WsClient:
    def __init__(self, handler: "HoldingsHandler") -> None:
        self.handler = handler
        self.lock = threading.Lock()
        self.alive = True

    def send_json(self, obj: Any) -> None:
        if not self.alive:
            return
        try:
            self.send_text(json.dumps(obj, ensure_ascii=False))
        except Exception:  # noqa: BLE001
            self.alive = False

    def send_text(self, text: str) -> None:
        payload = text.encode("utf-8")
        header = bytearray()
        n = len(payload)
        header.append(0x81)  # FIN + text
        if n < 126:
            header.append(n)
        elif n < (1 << 16):
            header.append(126)
            header.extend(struct.pack("!H", n))
        else:
            header.append(127)
            header.extend(struct.pack("!Q", n))
        with self.lock:
            self.handler.connection.sendall(header + payload)


def _broadcast(obj: Any) -> None:
    dead: list[WsClient] = []
    with _clients_lock:
        clients = list(_clients)
    for c in clients:
        try:
            c.send_json(obj)
        except Exception:  # noqa: BLE001
            dead.append(c)
    if dead:
        with _clients_lock:
            for c in dead:
                _clients.discard(c)
                c.alive = False


def _status_payload() -> dict[str, Any]:
    with _lock:
        return dict(_state)


def _push_holdings() -> None:
    try:
        data = snapshot()
    except Exception as e:  # noqa: BLE001
        _broadcast({"type": "error", "message": str(e)})
        return
    _broadcast({"type": "holdings", "data": data})
    _broadcast({"type": "status", "data": _status_payload()})


def _do_refresh() -> None:
    with _lock:
        if _state["refreshing"]:
            return
        _state["refreshing"] = True
        _state["last_error"] = None
        _state["last_refresh_started_at"] = time.time()
    _broadcast({"type": "status", "data": _status_payload()})
    try:
        data = refresh_and_persist()
        with _lock:
            _state["last_refresh_finished_at"] = time.time()
        _broadcast({"type": "holdings", "data": data})
    except Exception as e:  # noqa: BLE001
        with _lock:
            _state["last_error"] = str(e)
        _broadcast({"type": "error", "message": str(e)})
    finally:
        with _lock:
            _state["refreshing"] = False
        _broadcast({"type": "status", "data": _status_payload()})


def _watch_portfolio(quote_interval_sec: float | None) -> None:
    """Watch portfolio.yaml mtime; optionally auto-refresh quotes."""
    last_mtime: float | None = None
    last_quote = 0.0
    while not _stop.is_set():
        path = PORTFOLIO if PORTFOLIO.exists() else None
        if path is not None:
            try:
                mtime = path.stat().st_mtime
            except OSError:
                mtime = None
            if mtime is not None and mtime != last_mtime:
                last_mtime = mtime
                _push_holdings()
        if quote_interval_sec and quote_interval_sec > 0:
            now = time.time()
            if now - last_quote >= quote_interval_sec:
                last_quote = now
                with _lock:
                    busy = _state["refreshing"]
                if not busy:
                    threading.Thread(target=_do_refresh, daemon=True).start()
        _stop.wait(1.0)


def _ws_accept_key(key: str) -> str:
    digest = hashlib.sha1((key + WS_GUID).encode("ascii")).digest()
    return base64.b64encode(digest).decode("ascii")


def _recv_exact(conn: Any, n: int) -> bytes:
    buf = b""
    while len(buf) < n:
        chunk = conn.recv(n - len(buf))
        if not chunk:
            raise ConnectionError("socket closed")
        buf += chunk
    return buf


def _read_ws_frame(conn: Any) -> tuple[int, bytes]:
    hdr = _recv_exact(conn, 2)
    opcode = hdr[0] & 0x0F
    masked = (hdr[1] & 0x80) != 0
    length = hdr[1] & 0x7F
    if length == 126:
        length = struct.unpack("!H", _recv_exact(conn, 2))[0]
    elif length == 127:
        length = struct.unpack("!Q", _recv_exact(conn, 8))[0]
    mask = _recv_exact(conn, 4) if masked else b""
    payload = _recv_exact(conn, length) if length else b""
    if masked:
        payload = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
    return opcode, payload


def _json_bytes(obj: Any, status: int = 200) -> tuple[int, bytes, str]:
    body = json.dumps(obj, ensure_ascii=False, indent=2).encode("utf-8")
    return status, body, "application/json; charset=utf-8"


class HoldingsHandler(BaseHTTPRequestHandler):
    server_version = "LuckyCatHoldings/0.2"

    def log_message(self, fmt: str, *args: Any) -> None:
        import sys

        sys.stderr.write("%s - %s\n" % (self.address_string(), fmt % args))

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
        if path == "/ws":
            self._handle_websocket()
            return
        if path == "/":
            self._send(200, INDEX_HTML.encode("utf-8"), "text/html; charset=utf-8")
            return
        if path == "/api/holdings":
            try:
                status, body, ctype = _json_bytes(snapshot())
            except Exception as e:  # noqa: BLE001
                status, body, ctype = _json_bytes({"error": str(e)}, 500)
            self._send(status, body, ctype)
            return
        if path == "/api/status":
            st = _status_payload()
            try:
                st["fetched_at"] = snapshot().get("fetched_at")
                st["ws_clients"] = len(_clients)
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
        with _lock:
            if _state["refreshing"]:
                status, body, ctype = _json_bytes({"error": "已有刷新在进行中"}, 409)
                self._send(status, body, ctype)
                return
        if async_mode:
            threading.Thread(target=_do_refresh, daemon=True).start()
            status, body, ctype = _json_bytes({"ok": True, "refreshing": True})
            self._send(status, body, ctype)
            return
        # sync path still supported
        try:
            with _lock:
                _state["refreshing"] = True
                _state["last_error"] = None
                _state["last_refresh_started_at"] = time.time()
            data = refresh_and_persist()
            with _lock:
                _state["last_refresh_finished_at"] = time.time()
            _broadcast({"type": "holdings", "data": data})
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
            _broadcast({"type": "status", "data": _status_payload()})

    def _handle_websocket(self) -> None:
        key = self.headers.get("Sec-WebSocket-Key")
        if not key or self.headers.get("Upgrade", "").lower() != "websocket":
            self._send(400, b'{"error":"expected websocket upgrade"}', "application/json")
            return
        accept = _ws_accept_key(key)
        self.send_response(101, "Switching Protocols")
        self.send_header("Upgrade", "websocket")
        self.send_header("Connection", "Upgrade")
        self.send_header("Sec-WebSocket-Accept", accept)
        self.end_headers()

        client = WsClient(self)
        with _clients_lock:
            _clients.add(client)
        # initial push
        try:
            client.send_json({"type": "status", "data": _status_payload()})
            client.send_json({"type": "holdings", "data": snapshot()})
        except Exception:  # noqa: BLE001
            pass

        conn = self.connection
        try:
            while not _stop.is_set() and client.alive:
                opcode, payload = _read_ws_frame(conn)
                if opcode == 0x8:  # close
                    break
                if opcode == 0x9:  # ping
                    # pong
                    frame = bytearray([0x8A, len(payload)]) + payload
                    with client.lock:
                        conn.sendall(frame)
                    continue
                if opcode != 0x1:
                    continue
                try:
                    msg = json.loads(payload.decode("utf-8"))
                except Exception:  # noqa: BLE001
                    continue
                op = (msg or {}).get("op")
                if op in {"subscribe", "snapshot"}:
                    client.send_json({"type": "holdings", "data": snapshot()})
                    client.send_json({"type": "status", "data": _status_payload()})
                elif op == "refresh":
                    threading.Thread(target=_do_refresh, daemon=True).start()
                    client.send_json({"type": "status", "data": _status_payload()})
                elif op == "ping":
                    client.send_json({"type": "pong", "ts": time.time()})
        except Exception:  # noqa: BLE001
            pass
        finally:
            client.alive = False
            with _clients_lock:
                _clients.discard(client)


def serve(
    host: str = "127.0.0.1",
    port: int = 8765,
    open_browser: bool = False,
    quote_interval_sec: float | None = None,
) -> None:
    _stop.clear()
    watcher = threading.Thread(
        target=_watch_portfolio,
        args=(quote_interval_sec,),
        daemon=True,
    )
    watcher.start()
    httpd = ThreadingHTTPServer((host, port), HoldingsHandler)
    url = f"http://{host}:{port}/"
    print(f"LuckyCat 持仓看板: {url}", flush=True)
    print(f"WebSocket: ws://{host}:{port}/ws", flush=True)
    if quote_interval_sec:
        print(f"自动拉行情间隔: {quote_interval_sec:.0f}s", flush=True)
    print("Ctrl+C 停止。portfolio.yaml 变更与行情刷新会经 WS 推送。", flush=True)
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
        _stop.set()
        httpd.server_close()
