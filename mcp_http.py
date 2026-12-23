#!/usr/bin/env python3
"""
<aikiss>
{
  "unit_id": "mcp_http",
  "purpose": "Pure stdlib loopback HTTP MCP Streamable server (Blender-style live bridge) for AIKISS: WORKSPACE.",
  "temporal_mode": "stateful_session",
  "inputs": {
    "http": "POST /mcp (JSON-RPC 2.0), GET /health, DELETE /mcp"
  },
  "outputs": {
    "http": "JSON-RPC 2.0 HTTP responses with Host/Origin checks and optional Bearer auth"
  }
}
</aikiss>
"""
# AIKISS: WORKSPACE by Milan Kazarka
from __future__ import annotations

import argparse
import hmac
import json
import os
import secrets
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable
from urllib.parse import urlparse

import mcp_server

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8765
_LOCAL_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})


def _is_allowed_host(host_header: str) -> bool:
    if not host_header:
        return True
    parsed = urlparse(f"//{host_header}")
    return (parsed.hostname or "").lower() in _LOCAL_HOSTS


def _is_allowed_origin(origin_header: str) -> bool:
    if not origin_header:
        return True
    parsed = urlparse(origin_header)
    return (parsed.hostname or "").lower() in _LOCAL_HOSTS


def _format_event(req_obj: Any, status: int, ms: float) -> str:
    if isinstance(req_obj, dict):
        method = str(req_obj.get("method", "?"))
        params = req_obj.get("params") or {}
        if method == "tools/call" and isinstance(params, dict):
            return f"[MCP] {method} {params.get('name', '?')} -> HTTP {status} ({ms:.1f}ms)"
        return f"[MCP] {method} -> HTTP {status} ({ms:.1f}ms)"
    if isinstance(req_obj, list):
        return f"[MCP] batch[{len(req_obj)}] -> HTTP {status} ({ms:.1f}ms)"
    return f"[MCP] request -> HTTP {status} ({ms:.1f}ms)"


class McpHttpController:
    """Thread-safe controller embedding the HTTP MCP bridge inside ./aw or standalone."""

    def __init__(self, on_event: Callable[[str], None] | None = None) -> None:
        self._server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self._on_event = on_event
        self.host = DEFAULT_HOST
        self.port = DEFAULT_PORT
        self.token = ""
        self.require_auth = True
        self.started_at = 0.0
        self.requests = 0
        self.sessions: set[str] = set()
        self._lock = threading.Lock()

    @property
    def url(self) -> str:
        return f"http://{self.host}:{self.port}/mcp"

    @property
    def is_running(self) -> bool:
        return self._server is not None and self._thread is not None and self._thread.is_alive()

    def _emit(self, line: str) -> None:
        if self._on_event is not None:
            try:
                self._on_event(line)
            except Exception:
                pass

    def _make_handler(self) -> type[BaseHTTPRequestHandler]:
        ctrl = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, _fmt: str, *_args: Any) -> None:
                return

            def _send_json(self, code: int, payload: Any, extra_headers: dict[str, str] | None = None) -> None:
                body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                for k, v in (extra_headers or {}).items():
                    self.send_header(k, v)
                self.end_headers()
                self.wfile.write(body)

            def _check_local_and_auth(self) -> bool:
                if not _is_allowed_host(self.headers.get("Host", "")):
                    self._send_json(403, {"error": "Forbidden host header"})
                    return False
                if not _is_allowed_origin(self.headers.get("Origin", "")):
                    self._send_json(403, {"error": "Forbidden origin header"})
                    return False
                if ctrl.require_auth:
                    auth = self.headers.get("Authorization", "")
                    expected = f"Bearer {ctrl.token}"
                    if not hmac.compare_digest(auth, expected):
                        self._send_json(401, {"error": "Unauthorized: valid Bearer token required"})
                        return False
                return True

            def do_GET(self) -> None:  # noqa: N802
                path = urlparse(self.path).path
                if path == "/health":
                    self._send_json(200, {"ok": True, "server": "aikiss-workspace", "requests": ctrl.requests, "uptime_s": round(time.monotonic() - ctrl.started_at, 1)})
                    return
                if path == "/mcp":
                    self._send_json(405, {"error": "Use POST /mcp for JSON-RPC 2.0 requests"})
                    return
                self._send_json(404, {"error": "Not found"})

            def do_DELETE(self) -> None:  # noqa: N802
                if urlparse(self.path).path != "/mcp":
                    self._send_json(404, {"error": "Not found"})
                    return
                if not self._check_local_and_auth():
                    return
                sid = self.headers.get("Mcp-Session-Id", "")
                with ctrl._lock:
                    ctrl.sessions.discard(sid)
                self._send_json(200, {"closed": True})

            def do_POST(self) -> None:  # noqa: N802
                if urlparse(self.path).path != "/mcp":
                    self._send_json(404, {"error": "Not found"})
                    return
                if not self._check_local_and_auth():
                    return
                t0 = time.monotonic()
                try:
                    length = int(self.headers.get("Content-Length", "0"))
                except ValueError:
                    self._send_json(400, {"error": "Invalid Content-Length"})
                    return
                raw = self.rfile.read(length) if length > 0 else b""
                try:
                    payload = json.loads(raw.decode("utf-8"))
                except Exception as exc:
                    self._send_json(400, {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": f"Parse error: {exc}"}})
                    return

                extra: dict[str, str] = {}
                if isinstance(payload, list):
                    responses = [r for item in payload if isinstance(item, dict) and (r := mcp_server.dispatch_message(item)) is not None]
                    status = 200 if responses else 202
                    resp_body: Any = responses
                elif isinstance(payload, dict):
                    if payload.get("method") == "initialize":
                        sid = secrets.token_hex(12)
                        with ctrl._lock:
                            ctrl.sessions.add(sid)
                        extra["Mcp-Session-Id"] = sid
                    resp = mcp_server.dispatch_message(payload)
                    status = 200 if resp is not None else 202
                    resp_body = resp
                else:
                    self._send_json(400, {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Expected JSON object or array"}})
                    return

                with ctrl._lock:
                    ctrl.requests += 1
                if status == 202:
                    self.send_response(202)
                    self.send_header("Content-Length", "0")
                    for k, v in extra.items():
                        self.send_header(k, v)
                    self.end_headers()
                else:
                    self._send_json(200, resp_body, extra_headers=extra)
                ctrl._emit(_format_event(payload, status, (time.monotonic() - t0) * 1000.0))

        return Handler

    def start(self, host: str = DEFAULT_HOST, port: int = DEFAULT_PORT, token: str = "", require_auth: bool = True) -> dict[str, Any]:
        if self.is_running:
            return self.status()
        if host not in _LOCAL_HOSTS:
            raise ValueError(f"Refusing non-loopback bind '{host}'; use 127.0.0.1 and an explicit TLS tunnel for remote access.")
        self.host = host
        self.require_auth = bool(require_auth)
        self.token = (token or os.getenv("AIKISS_MCP_TOKEN") or secrets.token_urlsafe(24)) if self.require_auth else ""
        self._server = ThreadingHTTPServer((self.host, int(port)), self._make_handler())
        self.port = int(self._server.server_address[1])
        self.started_at = time.monotonic()
        self.requests = 0
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True, name="aikiss-mcp-http")
        self._thread.start()
        return self.status()

    def stop(self) -> dict[str, Any]:
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
            self._server = None
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None
        self.sessions.clear()
        return {"running": False, "url": self.url}

    def status(self) -> dict[str, Any]:
        return {
            "running": self.is_running,
            "url": self.url,
            "health_url": f"http://{self.host}:{self.port}/health",
            "auth_required": self.require_auth,
            "token": self.token if self.require_auth else None,
            "requests": self.requests,
        }


def print_startup_banner(info: dict[str, Any]) -> None:
    print(f"  ✓ MCP HTTP bridge listening at {info['url']} (health: {info['health_url']})", flush=True)
    if info["auth_required"]:
        tok = info["token"]
        print(f"  • Bearer token : {tok}", flush=True)
        print(f"  • Quick test   : curl -s {info['url']} -H 'Authorization: Bearer {tok}' -H 'Content-Type: application/json' -d '{{\"jsonrpc\":\"2.0\",\"id\":1,\"method\":\"tools/call\",\"params\":{{\"name\":\"aw_status\",\"arguments\":{{}}}}}}'", flush=True)
        print(f"  • Stdio proxy  : ./aw mcp --connect {info['url']} --token {tok}", flush=True)
    else:
        print("  ⚠ Auth disabled (--no-auth); loopback 127.0.0.1 only.", flush=True)
        print(f"  • Quick test   : curl -s {info['url']} -H 'Content-Type: application/json' -d '{{\"jsonrpc\":\"2.0\",\"id\":1,\"method\":\"tools/call\",\"params\":{{\"name\":\"aw_status\",\"arguments\":{{}}}}}}'", flush=True)


def main() -> None:
    parser = argparse.ArgumentParser(description="Run AIKISS: WORKSPACE local HTTP MCP server (Blender-style bridge).")
    parser.add_argument("--host", default=DEFAULT_HOST, help="Loopback bind host (default: 127.0.0.1).")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT, help="TCP port (default: 8765).")
    parser.add_argument("--token", default="", help="Bearer token (defaults to AIKISS_MCP_TOKEN or random session token).")
    parser.add_argument("--no-auth", action="store_true", help="Disable Bearer token check for quick local testing.")
    args = parser.parse_args()

    ctrl = McpHttpController(on_event=lambda ln: print(f"  {ln}", flush=True))
    info = ctrl.start(host=args.host, port=args.port, token=args.token, require_auth=not args.no_auth)
    print_startup_banner(info)
    print("  Press Ctrl+C to stop.\n", flush=True)
    try:
        while ctrl.is_running:
            time.sleep(0.5)
    except KeyboardInterrupt:
        print("\n  Stopping MCP HTTP bridge...", flush=True)
        ctrl.stop()


if __name__ == "__main__":
    main()
