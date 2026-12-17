# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (c) 2026 Orebit (Ghozian Islam Karami)
"""Opt-in loopback desktop MCP HTTP server (`127.0.0.1:<port>/mcp`, JSON-RPC 2.0).

Matches the security posture and protocol contract of `orebit-ops` (`MCPController`):
- Off by default; refuses any bind address other than `127.0.0.1`
- Cryptographic Bearer token (`secrets.token_urlsafe(32)`) checked via `hmac.compare_digest`
- Rejects non-loopback `Host` (`403`, DNS-rebinding defense)
- Rejects any `Origin` header or non-empty `Sec-Fetch-Site` (`403`, zero CORS headers)
- Sliding-window rate limit (`429`) and bounded request body (`413`)
- Bridges `tools/list` and `tools/call` to `window.OrebitCommands` (`window.PitOptCommands`) in the active UI tab.
"""
from __future__ import annotations

import base64
import collections
import hmac
import json
import math
import re
import secrets
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

MCP_PROTOCOL_VERSION = "2025-03-26"
MCP_SERVER_NAME = "pitopt-desktop-mcp"
MCP_RATE_LIMIT_MAX = 120
MCP_RATE_LIMIT_WINDOW = 60.0
MCP_MAX_BODY_BYTES = 256 * 1024
MCP_BRIDGE_LIST_TIMEOUT = 5.0
MCP_BRIDGE_CALL_TIMEOUT = 30.0
MCP_BRIDGE_POLL_TIMEOUT = 15.0


def _to_wire_name(cmd_name: str) -> str:
    return re.sub(r"[^a-zA-Z0-9_-]", "_", str(cmd_name))


def _from_wire_name(wire_name: str, known_commands: list[dict] | None = None) -> str:
    if known_commands:
        for c in known_commands:
            name = c.get("name")
            if isinstance(name, str) and (_to_wire_name(name) == wire_name or name == wire_name):
                return name
    return wire_name.replace("_", ".", 1) if "." not in wire_name and "_" in wire_name else wire_name


def _command_to_mcp_tool(cmd: dict) -> dict:
    params = cmd.get("params") if isinstance(cmd.get("params"), dict) else {}
    properties = {}
    required = []
    for k, spec in params.items():
        if isinstance(spec, dict):
            prop = {"type": str(spec.get("type") or "string")}
            if spec.get("description"):
                prop["description"] = str(spec["description"])
            if spec.get("required"):
                required.append(k)
            properties[k] = prop
        else:
            properties[k] = {"type": "string", "description": str(spec)}
    schema: dict = {"type": "object", "properties": properties}
    if required:
        schema["required"] = required
    return {
        "name": _to_wire_name(cmd["name"]),
        "description": str(cmd.get("description") or cmd["name"]),
        "inputSchema": schema,
    }


def _reject_json_constant(val: str):
    raise ValueError(f"Non-finite JSON constant rejected: {val}")


class _SlidingWindowLimiter:
    def __init__(self, max_requests: int, window_seconds: float) -> None:
        self.max_requests = int(max_requests)
        self.window_seconds = float(window_seconds)
        self._lock = threading.Lock()
        self._hits: collections.deque[float] = collections.deque()

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()

    def allow(self) -> tuple[bool, int]:
        now = time.monotonic()
        cutoff = now - self.window_seconds
        with self._lock:
            while self._hits and self._hits[0] <= cutoff:
                self._hits.popleft()
            if len(self._hits) >= self.max_requests:
                retry = max(1, int(math.ceil(self._hits[0] + self.window_seconds - now)))
                return False, retry
            self._hits.append(now)
            return True, 0


class _ExclusiveLoopbackServer(ThreadingHTTPServer):
    allow_reuse_address = False
    daemon_threads = True


def _make_mcp_handler(controller: MCPController):
    version = __import__("pitopt").__version__

    class MCPHandler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            return

        def _send_json(self, status: int, body: dict, extra_headers: dict | None = None) -> None:
            raw = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            for k, v in (extra_headers or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(raw)

        def _send_empty(self, status: int) -> None:
            self.send_response(status)
            self.send_header("Content-Length", "0")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()

        def _guard_request(self) -> bool:
            if self.client_address[0] != "127.0.0.1":
                self._send_json(403, {"error": "Forbidden"})
                return False
            host_hdr = (self.headers.get("Host") or "").strip().lower()
            expected_port = controller._port
            allowed_hosts = {f"127.0.0.1:{expected_port}", "127.0.0.1"}
            if host_hdr not in allowed_hosts:
                self._send_json(403, {"error": "Forbidden"})
                return False
            if self.headers.get("Origin") is not None:
                self._send_json(403, {"error": "Forbidden"})
                return False
            sfs = self.headers.get("Sec-Fetch-Site")
            if sfs is not None and sfs.strip().lower() not in ("", "none"):
                self._send_json(403, {"error": "Forbidden"})
                return False
            auth_headers = self.headers.get_all("Authorization") or []
            if len(auth_headers) != 1:
                self._send_json(401, {"error": "Unauthorized"}, {"WWW-Authenticate": "Bearer"})
                return False
            parts = auth_headers[0].split(" ", 1)
            active_token = controller.get_token()
            if (
                len(parts) != 2
                or parts[0] != "Bearer"
                or not parts[1]
                or not active_token
                or not hmac.compare_digest(parts[1], active_token)
            ):
                self._send_json(401, {"error": "Unauthorized"}, {"WWW-Authenticate": "Bearer"})
                return False
            allowed, retry_after = controller.rate_limiter.allow()
            if not allowed:
                self._send_json(429, {"error": "Too Many Requests"}, {"Retry-After": str(retry_after)})
                return False
            if self.path.split("?", 1)[0] != "/mcp":
                self._send_json(404, {"error": "Not Found"})
                return False
            return True

        def _handle_non_post(self) -> None:
            if not self._guard_request():
                return
            self._send_json(405, {"error": "Method Not Allowed"}, {"Allow": "POST"})

        do_GET = _handle_non_post  # noqa: N815
        do_HEAD = _handle_non_post  # noqa: N815
        do_OPTIONS = _handle_non_post  # noqa: N815
        do_PUT = _handle_non_post  # noqa: N815
        do_DELETE = _handle_non_post  # noqa: N815
        do_PATCH = _handle_non_post  # noqa: N815

        def do_POST(self) -> None:  # noqa: N802
            if not self._guard_request():
                return
            if self.headers.get("Transfer-Encoding"):
                self._send_json(400, {"error": "Bad Request"})
                return
            cl_raw = self.headers.get("Content-Length")
            if cl_raw is None:
                self._send_json(400, {"error": "Bad Request"})
                return
            try:
                length = int(cl_raw)
            except (ValueError, TypeError):
                self._send_json(400, {"error": "Bad Request"})
                return
            if length <= 0:
                self._send_json(400, {"error": "Bad Request"})
                return
            if length > controller.max_body_bytes:
                self._send_json(413, {"error": "Payload Too Large"})
                return
            if self.headers.get("Content-Type") is not None and self.headers.get_content_type() != "application/json":
                self._send_json(400, {"error": "Bad Request"})
                return
            raw = self.rfile.read(length)
            if len(raw) != length:
                self._send_json(400, {"error": "Bad Request"})
                return
            try:
                payload = json.loads(raw.decode("utf-8"), parse_constant=_reject_json_constant)
            except (UnicodeDecodeError, ValueError, TypeError):
                self._send_json(400, {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}})
                return
            if not isinstance(payload, dict) or payload.get("jsonrpc") != "2.0" or not isinstance(payload.get("method"), str) or not payload["method"]:
                self._send_json(
                    400,
                    {"jsonrpc": "2.0", "id": payload.get("id") if isinstance(payload, dict) else None, "error": {"code": -32600, "message": "Invalid Request"}},
                )
                return

            method = payload["method"]
            has_id = "id" in payload
            req_id = payload.get("id")
            params = payload.get("params")

            if method == "notifications/initialized":
                if not has_id or req_id is None:
                    self._send_empty(202)
                else:
                    self._send_json(200, {"jsonrpc": "2.0", "id": req_id, "result": {}})
                return

            if not has_id:
                self._send_empty(202)
                return

            if method == "initialize":
                self._send_json(
                    200,
                    {
                        "jsonrpc": "2.0",
                        "id": req_id,
                        "result": {
                            "protocolVersion": MCP_PROTOCOL_VERSION,
                            "capabilities": {"tools": {"listChanged": False}},
                            "instructions": "Use plot_capture for the active chart or plot_custom for supplied series. Show returned PNG images inline when supported. To share a report, call report_sharePdf if listed and wait for in-app confirmation. Preserve the PDF attachment.",
                            "serverInfo": {"name": MCP_SERVER_NAME, "version": version},
                        },
                    },
                )
                return

            if method == "ping":
                self._send_json(200, {"jsonrpc": "2.0", "id": req_id, "result": {}})
                return

            if method == "tools/list":
                ok_res, cmds, err = controller.dispatch_bridge("list", timeout=controller.list_timeout)
                if not ok_res or not isinstance(cmds, list):
                    self._send_json(
                        200,
                        {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32002, "message": err or "Active PitOpt page unavailable"}},
                    )
                    return
                controller._last_commands = cmds
                tools = [_command_to_mcp_tool(c) for c in cmds if isinstance(c, dict) and isinstance(c.get("name"), str)]
                self._send_json(200, {"jsonrpc": "2.0", "id": req_id, "result": {"tools": tools}})
                return

            if method == "tools/call":
                if not isinstance(params, dict):
                    self._send_json(200, {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32602, "message": "Invalid params"}})
                    return
                tool_name = params.get("name")
                tool_args = params.get("arguments")
                if tool_args is None:
                    tool_args = {}
                if not isinstance(tool_name, str) or not tool_name.strip() or len(tool_name) > 128 or not isinstance(tool_args, dict):
                    self._send_json(200, {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32602, "message": "Invalid tool call params"}})
                    return
                resolved_name = _from_wire_name(tool_name.strip(), controller._last_commands)
                ok_res, cmd_result, err = controller.dispatch_bridge(
                    "call", name=resolved_name, arguments=tool_args, timeout=controller.call_timeout
                )
                if not ok_res or not isinstance(cmd_result, dict):
                    self._send_json(
                        200,
                        {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32002, "message": err or "Command bridge failed"}},
                    )
                    return
                attachment = cmd_result.pop("_mcp_attachment", None)
                content = [{"type": "text", "text": json.dumps(cmd_result, ensure_ascii=False)}]
                if cmd_result.get("ok") and isinstance(attachment, dict):
                    data, mime, name = (attachment.get(k) for k in ("data", "mime", "name"))
                    if mime in ("image/png", "application/pdf") and isinstance(data, str) and len(data) <= 6 * 1024 * 1024:
                        try:
                            raw = base64.b64decode(data, validate=True)
                        except ValueError:
                            raw = b""
                        if mime == "image/png" and raw.startswith(b"\x89PNG\r\n\x1a\n"):
                            content.insert(0, {"type": "image", "mimeType": mime, "data": data})
                        elif mime == "application/pdf" and raw.startswith(b"%PDF-") and isinstance(name, str) and re.fullmatch(r"[A-Za-z0-9_.-]{1,120}\.pdf", name):
                            content.append({"type": "resource", "resource": {"uri": "orebit://report/" + name, "mimeType": mime, "blob": data}})
                    if len(content) == 1:
                        cmd_result = {"ok": False, "reason": "Attachment is invalid or exceeds the MCP transfer limit. Save it from the app."}
                        content = [{"type": "text", "text": cmd_result["reason"]}]
                self._send_json(
                    200,
                    {
                        "jsonrpc": "2.0",
                        "id": req_id,
                        "result": {
                            "content": content,
                            "structuredContent": cmd_result,
                            "isError": not bool(cmd_result.get("ok")),
                        },
                    },
                )
                return

            self._send_json(200, {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32601, "message": "Method not found"}})

    return MCPHandler


class MCPController:
    """Lifecycle and browser-tab bridge coordinator for PitOpt's opt-in loopback MCP server."""

    def __init__(
        self,
        rate_limit_max: int = MCP_RATE_LIMIT_MAX,
        rate_limit_window: float = MCP_RATE_LIMIT_WINDOW,
        max_body_bytes: int = MCP_MAX_BODY_BYTES,
        list_timeout: float = MCP_BRIDGE_LIST_TIMEOUT,
        call_timeout: float = MCP_BRIDGE_CALL_TIMEOUT,
        poll_timeout: float = MCP_BRIDGE_POLL_TIMEOUT,
    ) -> None:
        self._lock = threading.Lock()
        self._cond = threading.Condition(self._lock)
        self.enabled = False
        self._server: _ExclusiveLoopbackServer | None = None
        self._thread: threading.Thread | None = None
        self._port: int | None = None
        self._token: str | None = None
        self.rate_limiter = _SlidingWindowLimiter(rate_limit_max, rate_limit_window)
        self.max_body_bytes = int(max_body_bytes)
        self.list_timeout = float(list_timeout)
        self.call_timeout = float(call_timeout)
        self.poll_timeout = float(poll_timeout)
        self._clients: dict[str, dict] = {}
        self._active_client_id: str | None = None
        self._pending: dict[str, dict] = {}
        self._last_commands: list[dict] = []

    def get_token(self) -> str | None:
        with self._lock:
            return self._token if self.enabled else None

    def status(self, include_token: bool = False) -> dict:
        with self._lock:
            out: dict = {
                "enabled": bool(self.enabled),
                "url": f"http://127.0.0.1:{self._port}/mcp" if self.enabled and self._port else None,
                "port": self._port if self.enabled else None,
            }
            if include_token and self.enabled:
                out["token"] = self._token
            return out

    def enable(self, host: str = "127.0.0.1", port: int = 0) -> dict:
        if host != "127.0.0.1":
            raise ValueError("MCP server may only bind to loopback 127.0.0.1")
        with self._lock:
            if self.enabled and self._server is not None:
                return {
                    "enabled": True,
                    "url": f"http://127.0.0.1:{self._port}/mcp",
                    "port": self._port,
                    "token": self._token,
                }
            handler = _make_mcp_handler(self)
            server = _ExclusiveLoopbackServer((host, int(port)), handler)
            self._server = server
            self._port = server.server_port
            self._token = secrets.token_urlsafe(32)
            self.enabled = True
            self.rate_limiter.reset()
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            self._thread = thread
            thread.start()
            return {
                "enabled": True,
                "url": f"http://127.0.0.1:{self._port}/mcp",
                "port": self._port,
                "token": self._token,
            }

    def rotate_token(self) -> dict:
        with self._lock:
            if not self.enabled or not self._port:
                return {"enabled": False, "url": None, "port": None, "error": "MCP server is off"}
            self._token = secrets.token_urlsafe(32)
            return {
                "enabled": True,
                "url": f"http://127.0.0.1:{self._port}/mcp",
                "port": self._port,
                "token": self._token,
            }

    def disable(self) -> dict:
        with self._cond:
            server = self._server
            self._server = None
            self._thread = None
            self._port = None
            self._token = None
            self.enabled = False
            for client in self._clients.values():
                client["queue"].clear()
            for job in self._pending.values():
                job["error"] = "MCP server disabled"
                job["done"] = True
                job["event"].set()
            self._cond.notify_all()
        if server is not None:
            try:
                server.shutdown()
            except Exception:
                pass
            try:
                server.server_close()
            except Exception:
                pass
        return {"enabled": False, "url": None, "port": None}

    def _select_client_locked(self) -> str | None:
        now = time.monotonic()
        stale = [cid for cid, info in self._clients.items() if now - info["last_seen"] > max(30.0, self.poll_timeout + 15.0)]
        for cid in stale:
            self._clients.pop(cid, None)
        if self._active_client_id and self._active_client_id in self._clients:
            return self._active_client_id
        if not self._clients:
            self._active_client_id = None
            return None
        newest = max(self._clients.items(), key=lambda item: item[1]["last_seen"])[0]
        self._active_client_id = newest
        return newest

    def poll_bridge(self, client_id: str, timeout: float | None = None) -> dict:
        wait_timeout = self.poll_timeout if timeout is None else float(timeout)
        with self._cond:
            if not self.enabled:
                return {"enabled": False, "job": None}
            client = self._clients.get(client_id)
            if client is None:
                client = {"last_seen": time.monotonic(), "queue": collections.deque()}
                self._clients[client_id] = client
            else:
                client["last_seen"] = time.monotonic()
            self._active_client_id = client_id
            self._cond.notify_all()
            deadline = time.monotonic() + wait_timeout
            while self.enabled and not client["queue"]:
                rem = deadline - time.monotonic()
                if rem <= 0:
                    break
                self._cond.wait(timeout=rem)
            if not self.enabled:
                return {"enabled": False, "job": None}
            client["last_seen"] = time.monotonic()
            if client["queue"]:
                return {"enabled": True, "job": client["queue"].popleft()}
            return {"enabled": True, "job": None}

    def reply_bridge(self, job_id: str, ok: bool, result=None, error: str | None = None) -> bool:
        with self._cond:
            job = self._pending.get(job_id)
            if job is None:
                return False
            job["ok"] = bool(ok)
            job["result"] = result
            job["error"] = error
            job["done"] = True
            job["event"].set()
            return True

    def dispatch_bridge(self, job_type: str, name: str | None = None, arguments: dict | None = None, timeout: float | None = None):
        if job_type not in ("list", "call"):
            return False, None, "Unsupported bridge job"
        wait_timeout = float(timeout if timeout is not None else (self.list_timeout if job_type == "list" else self.call_timeout))
        job_id = secrets.token_urlsafe(16)
        event = threading.Event()
        job_payload: dict = {"id": job_id, "type": job_type}
        if job_type == "call":
            job_payload["name"] = str(name)
            job_payload["arguments"] = dict(arguments or {})
        with self._cond:
            if not self.enabled:
                return False, None, "MCP server is off"
            cid = self._select_client_locked()
            if cid is None:
                connect_deadline = time.monotonic() + min(2.5, wait_timeout)
                while self.enabled and cid is None:
                    rem = connect_deadline - time.monotonic()
                    if rem <= 0:
                        break
                    self._cond.wait(timeout=rem)
                    cid = self._select_client_locked()
            if not self.enabled:
                return False, None, "MCP server is off"
            if cid is None:
                return False, None, "No active PitOpt UI tab connected"
            self._pending[job_id] = {"event": event, "done": False, "ok": False, "result": None, "error": None}
            self._clients[cid]["queue"].append(job_payload)
            self._cond.notify_all()
        finished = event.wait(timeout=wait_timeout)
        with self._cond:
            rec = self._pending.pop(job_id, None)
        if not finished or rec is None:
            return False, None, "Timed out waiting for PitOpt UI response"
        if not rec["ok"]:
            return False, None, rec.get("error") or "PitOpt command execution failed"
        return True, rec.get("result"), None
