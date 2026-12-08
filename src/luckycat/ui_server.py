"""LuckyCat 本地控制台：持仓 + 行动看板 + 信号卡 + 流水线（HTTP + WebSocket）。"""

from __future__ import annotations

import base64
import hashlib
import json
import struct
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from .board_view import (
    action_board_snapshot,
    load_latest_pipeline,
    load_signals,
    pipeline_summary,
    save_latest_pipeline,
)
from . import paths
from .portfolio_view import refresh_and_persist, snapshot

WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
STATIC_DIR = Path(__file__).resolve().parent / "static"
CONSOLE_HTML = STATIC_DIR / "console.html"

_lock = threading.Lock()
_state: dict[str, Any] = {
    "refreshing": False,
    "running": False,
    "last_error": None,
    "last_refresh_started_at": None,
    "last_refresh_finished_at": None,
    "last_run_started_at": None,
    "last_run_finished_at": None,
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
        header = bytearray([0x81])
        n = len(payload)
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


def _push_board() -> None:
    try:
        board = action_board_snapshot()
        packed = load_signals(board.get("as_of"))
    except Exception as e:  # noqa: BLE001
        _broadcast({"type": "error", "message": str(e)})
        return
    _broadcast({"type": "board", "data": board})
    _broadcast({"type": "pipeline", "data": {
        **(load_latest_pipeline() or {}),
        "board": board,
        "signals": packed.get("signals") or {},
    }})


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


def _do_run_portfolio(*, gate: str | None = None, mode: str = "dry_run") -> dict[str, Any]:
    with _lock:
        if _state["running"]:
            raise RuntimeError("已有流水线在运行")
        _state["running"] = True
        _state["last_error"] = None
        _state["last_run_started_at"] = time.time()
    _broadcast({"type": "status", "data": _status_payload()})
    try:
        from datetime import datetime, timedelta, timezone

        from .graph import run_portfolio

        today = datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d")
        result = run_portfolio(
            mode=mode or "dry_run",
            as_of=today,
            liquidity_gate=gate,
        )
        summary = pipeline_summary(result)
        save_latest_pipeline(summary)
        with _lock:
            _state["last_run_finished_at"] = time.time()
        _broadcast({"type": "pipeline", "data": summary})
        if summary.get("board"):
            _broadcast({"type": "board", "data": summary["board"]})
        try:
            _broadcast({"type": "holdings", "data": snapshot()})
        except Exception:  # noqa: BLE001
            pass
        return summary
    except Exception as e:  # noqa: BLE001
        with _lock:
            _state["last_error"] = str(e)
        _broadcast({"type": "error", "message": str(e)})
        raise
    finally:
        with _lock:
            _state["running"] = False
        _broadcast({"type": "status", "data": _status_payload()})


def _do_run_symbol(code: str, *, mode: str = "dry_run") -> dict[str, Any]:
    from .graph import run_symbol

    result = run_symbol(code, mode=mode or "dry_run")
    summary = pipeline_summary(result)
    save_latest_pipeline(summary)
    card = (result.get("signals") or {}).get(code)
    _broadcast({"type": "pipeline", "data": summary})
    if summary.get("board"):
        _broadcast({"type": "board", "data": summary["board"]})
    return {"summary": summary, "card": card, "errors": result.get("errors") or []}


def _watch_portfolio(quote_interval_sec: float | None) -> None:
    last_mtime: float | None = None
    last_quote = 0.0
    while not _stop.is_set():
        path = paths.PORTFOLIO if paths.PORTFOLIO.exists() else None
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
                    busy = _state["refreshing"] or _state["running"]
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


def _read_json_body(handler: BaseHTTPRequestHandler) -> dict[str, Any]:
    length = int(handler.headers.get("Content-Length") or 0)
    if length <= 0:
        return {}
    raw = handler.rfile.read(length)
    try:
        data = json.loads(raw.decode("utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:  # noqa: BLE001
        return {}


class HoldingsHandler(BaseHTTPRequestHandler):
    server_version = "LuckyCatConsole/0.3"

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
        if path in ("/", "/index.html", "/console"):
            html = CONSOLE_HTML.read_text(encoding="utf-8").encode("utf-8")
            self._send(200, html, "text/html; charset=utf-8")
            return
        if path == "/api/holdings":
            try:
                status, body, ctype = _json_bytes(snapshot())
            except Exception as e:  # noqa: BLE001
                status, body, ctype = _json_bytes({"error": str(e)}, 500)
            self._send(status, body, ctype)
            return
        if path == "/api/board":
            try:
                status, body, ctype = _json_bytes(action_board_snapshot())
            except Exception as e:  # noqa: BLE001
                status, body, ctype = _json_bytes({"error": str(e)}, 500)
            self._send(status, body, ctype)
            return
        if path == "/api/signals":
            try:
                status, body, ctype = _json_bytes(load_signals())
            except Exception as e:  # noqa: BLE001
                status, body, ctype = _json_bytes({"error": str(e)}, 500)
            self._send(status, body, ctype)
            return
        if path == "/api/pipeline/latest":
            latest = load_latest_pipeline()
            if not latest:
                status, body, ctype = _json_bytes({"empty": True})
            else:
                status, body, ctype = _json_bytes(latest)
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
        body = _read_json_body(self)

        if path == "/api/refresh":
            async_mode = qs.get("async", ["0"])[0] in {"1", "true", "yes"}
            with _lock:
                if _state["refreshing"]:
                    status, raw, ctype = _json_bytes({"error": "已有刷新在进行中"}, 409)
                    self._send(status, raw, ctype)
                    return
            if async_mode:
                threading.Thread(target=_do_refresh, daemon=True).start()
                status, raw, ctype = _json_bytes({"ok": True, "refreshing": True})
                self._send(status, raw, ctype)
                return
            try:
                data = refresh_and_persist()
                _broadcast({"type": "holdings", "data": data})
                status, raw, ctype = _json_bytes(data)
                self._send(status, raw, ctype)
            except Exception as e:  # noqa: BLE001
                status, raw, ctype = _json_bytes({"error": str(e)}, 500)
                self._send(status, raw, ctype)
            return

        if path == "/api/run-portfolio":
            gate = body.get("gate") or None
            mode = body.get("mode") or "dry_run"
            async_mode = body.get("async") or qs.get("async", ["0"])[0] in {"1", "true", "yes"}
            if async_mode:
                def _job() -> None:
                    try:
                        _do_run_portfolio(gate=gate, mode=mode)
                    except Exception:  # noqa: BLE001
                        pass

                threading.Thread(target=_job, daemon=True).start()
                status, raw, ctype = _json_bytes({"ok": True, "running": True})
                self._send(status, raw, ctype)
                return
            try:
                summary = _do_run_portfolio(gate=gate, mode=mode)
                status, raw, ctype = _json_bytes(summary)
                self._send(status, raw, ctype)
            except Exception as e:  # noqa: BLE001
                status, raw, ctype = _json_bytes({"error": str(e)}, 500)
                self._send(status, raw, ctype)
            return

        if path == "/api/run-symbol":
            code = (body.get("code") or "").strip()
            if not code:
                status, raw, ctype = _json_bytes({"error": "缺少 code"}, 400)
                self._send(status, raw, ctype)
                return
            try:
                out = _do_run_symbol(code, mode=body.get("mode") or "dry_run")
                status, raw, ctype = _json_bytes(out)
                self._send(status, raw, ctype)
            except Exception as e:  # noqa: BLE001
                status, raw, ctype = _json_bytes({"error": str(e)}, 500)
                self._send(status, raw, ctype)
            return

        self._send(404, b'{"error":"not found"}', "application/json")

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
        try:
            client.send_json({"type": "status", "data": _status_payload()})
            client.send_json({"type": "holdings", "data": snapshot()})
            board = action_board_snapshot()
            client.send_json({"type": "board", "data": board})
            latest = load_latest_pipeline()
            if latest:
                client.send_json({"type": "pipeline", "data": latest})
        except Exception:  # noqa: BLE001
            pass

        conn = self.connection
        try:
            while not _stop.is_set() and client.alive:
                opcode, payload = _read_ws_frame(conn)
                if opcode == 0x8:
                    break
                if opcode == 0x9:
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
                    client.send_json({"type": "board", "data": action_board_snapshot()})
                    client.send_json({"type": "status", "data": _status_payload()})
                    latest = load_latest_pipeline()
                    if latest:
                        client.send_json({"type": "pipeline", "data": latest})
                elif op == "refresh":
                    threading.Thread(target=_do_refresh, daemon=True).start()
                elif op == "run_portfolio":
                    gate = msg.get("gate")
                    mode = msg.get("mode") or "dry_run"

                    def _job(g=gate, m=mode) -> None:
                        try:
                            _do_run_portfolio(gate=g, mode=m)
                        except Exception:  # noqa: BLE001
                            pass

                    threading.Thread(target=_job, daemon=True).start()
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
    print(f"LuckyCat 控制台: {url}", flush=True)
    print(f"WebSocket: ws://{host}:{port}/ws", flush=True)
    print("页签：持仓 · 行动看板 · 信号卡 · 流水线", flush=True)
    if quote_interval_sec:
        print(f"自动拉行情间隔: {quote_interval_sec:.0f}s", flush=True)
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
