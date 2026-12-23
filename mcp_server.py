#!/usr/bin/env python3
"""
<aikiss>
{
  "unit_id": "mcp_server",
  "purpose": "Zero-dependency stdlib MCP JSON-RPC 2.0 dispatcher, stdio server, and HTTP --connect bridge for AIKISS: WORKSPACE.",
  "temporal_mode": "stateful_session",
  "inputs": {
    "stdin": "Newline-delimited JSON-RPC 2.0 MCP messages"
  },
  "outputs": {
    "stdout": "Newline-delimited JSON-RPC 2.0 MCP responses"
  }
}
</aikiss>
"""
# AIKISS: WORKSPACE by Milan Kazarka
from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request
from typing import Any, Callable

# Reserve raw stdout strictly for JSON-RPC frames when invoked directly.
_PROTO_OUT = sys.stdout
if __name__ == "__main__":
    sys.stdout = sys.stderr

import mcp_ops  # noqa: E402

PROTOCOL_VERSION = "2024-11-05"
SERVER_INFO = {"name": "aikiss-workspace", "version": "1.1.0"}


def _schema(props: dict[str, Any], required: list[str] | None = None) -> dict[str, Any]:
    s: dict[str, Any] = {"type": "object", "properties": props, "additionalProperties": False}
    if required:
        s["required"] = required
    return s


def _tool(
    name: str,
    description: str,
    schema: dict[str, Any],
    handler: Callable[..., dict[str, Any]],
    *,
    read_only: bool = False,
    destructive: bool = False,
) -> dict[str, Any]:
    return {
        "name": name,
        "description": description,
        "inputSchema": schema,
        "annotations": {"readOnlyHint": read_only, "destructiveHint": destructive},
        "_handler": handler,
    }


TOOLS: list[dict[str, Any]] = [
    _tool("aw_status", "Show active project, role routing, AST limits, ARCH.md units, vault stats, and run lock.", _schema({}), lambda _a: mcp_ops.op_status(), read_only=True),
    _tool("aw_list_projects", "List saved snapshots in ./projects/ and highlight the active project.", _schema({}), lambda _a: mcp_ops.op_list_projects(), read_only=True),
    _tool("aw_read_artifact", "Read a bounded slice of a workspace text file (blocks .env, secrets, and binary files).", _schema({"path": {"type": "string"}, "start_line": {"type": "integer", "minimum": 1}, "end_line": {"type": "integer", "minimum": 1}}, ["path"]), lambda a: mcp_ops.op_read_artifact(a["path"], a.get("start_line", 1), a.get("end_line", 300)), read_only=True),
    _tool("aw_ast_lint", "Run AST line-budget and <aikiss> header lint across lib/, units/, and tests/.", _schema({}), lambda _a: mcp_ops.op_ast_lint(), read_only=True),
    _tool("aw_ast_manifest", "Extract the <aikiss> JSON symbol manifest for a Python module in lib/, units/, or tests/.", _schema({"path": {"type": "string"}}, ["path"]), lambda a: mcp_ops.op_ast_manifest(a["path"]), read_only=True),
    _tool("aw_ast_localize", "Extract the minimal failing AST symbol slice and 1-hop callee signatures from a traceback.", _schema({"path": {"type": "string"}, "traceback_text": {"type": "string"}, "fault_symbols": {"type": "array", "items": {"type": "string"}}}, ["path"]), lambda a: mcp_ops.op_ast_localize(a["path"], a.get("traceback_text", ""), a.get("fault_symbols")), read_only=True),
    _tool("aw_ast_patch_symbol", "Splice a replacement function/method into a Python file using AST verification and manifest sync.", _schema({"path": {"type": "string"}, "symbol": {"type": "string"}, "code": {"type": "string"}}, ["path", "symbol", "code"]), lambda a: mcp_ops.op_ast_patch_symbol(a["path"], a["symbol"], a["code"])),
    _tool("aw_vault_tree", "Read the curated vault/TREE.md capability map.", _schema({}), lambda _a: mcp_ops.op_vault_tree(), read_only=True),
    _tool("aw_vault_search", "Search reusable verified scripts, lib modules, classes, and functions in vault/INDEX.jsonl.", _schema({"query": {"type": "string"}, "kind": {"type": "string", "enum": ["", "script", "module", "class", "function"]}, "limit": {"type": "integer", "minimum": 1, "maximum": 30}}), lambda a: mcp_ops.op_vault_search(a.get("query", ""), a.get("kind", ""), a.get("limit", 10)), read_only=True),
    _tool("aw_vault_inspect", "Inspect a vault bundle/unit SPEC.md and optionally include source code.", _schema({"target": {"type": "string"}, "include_code": {"type": "boolean"}}, ["target"]), lambda a: mcp_ops.op_vault_inspect(a["target"], bool(a.get("include_code", False))), read_only=True),
    _tool("aw_vault_archive", "Archive verified units, lib modules, and tests into an immutable vault bundle.", _schema({"slug": {"type": "string"}}), lambda a: mcp_ops.op_vault_archive(a.get("slug", ""))),
    _tool("aw_write_goal", "Write or replace brief/goal.md.", _schema({"content": {"type": "string"}}, ["content"]), lambda a: mcp_ops.op_write_goal(a["content"])),
    _tool("aw_set_model", "Update provider/model/thinking routing for a role in config.yaml (validated strictly).", _schema({"role": {"type": "string"}, "provider": {"type": "string"}, "model": {"type": "string"}, "thinking": {"type": "string"}}, ["role", "provider", "model"]), lambda a: mcp_ops.op_set_model(a["role"], a["provider"], a["model"], a.get("thinking"))),
    _tool("aw_run_unit_tests", "Run AST gate, pytest -v, and CLI telemetry check for a single unit_id in ARCH.md.", _schema({"unit_id": {"type": "string"}}, ["unit_id"]), lambda a: mcp_ops.op_run_unit_tests(a["unit_id"])),
    _tool("aw_clean", "Soft or hard clean workspace artifacts (hard=true requires confirm=true).", _schema({"hard": {"type": "boolean"}, "confirm": {"type": "boolean"}}), lambda a: mcp_ops.op_clean(bool(a.get("hard", False)), bool(a.get("confirm", False))), destructive=True),
    _tool("aw_start_run", "Start an async pipeline run (mode: run | resume | request | continue) guarded by .aikiss_run.lock.", _schema({"mode": {"type": "string", "enum": ["run", "resume", "request", "continue"]}, "prompt": {"type": "string"}, "hard": {"type": "boolean"}, "local_fallback": {"type": "boolean"}}, ["mode"]), lambda a: mcp_ops.op_start_run(a["mode"], a.get("prompt", ""), bool(a.get("hard", False)), bool(a.get("local_fallback", False)))),
    _tool("aw_job_status", "Check status, ARCH.md unit progress, and log tail for an async job started by aw_start_run.", _schema({"job_id": {"type": "string"}, "tail_lines": {"type": "integer", "minimum": 1, "maximum": 400}}, ["job_id"]), lambda a: mcp_ops.op_job_status(a["job_id"], int(a.get("tail_lines", 50))), read_only=True),
    _tool("aw_job_cancel", "Terminate a running async job process group and clear its lock.", _schema({"job_id": {"type": "string"}}, ["job_id"]), lambda a: mcp_ops.op_job_cancel(a["job_id"]), destructive=True),
]

_TOOL_MAP = {t["name"]: t for t in TOOLS}


def _err(msg_id: Any, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": msg_id, "error": {"code": code, "message": message}}


def _ok(msg_id: Any, result: Any) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": msg_id, "result": result}


def dispatch_message(msg: dict[str, Any]) -> dict[str, Any] | None:
    """Processes one JSON-RPC 2.0 MCP message and returns a response dict (or None for notifications)."""
    msg_id = msg.get("id")
    method = msg.get("method")
    params = msg.get("params") or {}

    if not isinstance(method, str):
        return _err(msg_id, -32600, "Invalid Request: missing method") if msg_id is not None else None
    if msg_id is None:
        return None
    if method == "initialize":
        req_ver = params.get("protocolVersion")
        ver = str(req_ver) if isinstance(req_ver, str) and req_ver else PROTOCOL_VERSION
        return _ok(msg_id, {"protocolVersion": ver, "capabilities": {"tools": {}, "resources": {}}, "serverInfo": SERVER_INFO})
    if method == "ping":
        return _ok(msg_id, {})
    if method == "tools/list":
        return _ok(msg_id, {"tools": [{k: v for k, v in t.items() if k != "_handler"} for t in TOOLS]})
    if method == "tools/call":
        name = params.get("name")
        args = params.get("arguments") or {}
        tool = _TOOL_MAP.get(str(name))
        if tool is None:
            return _err(msg_id, -32602, f"Unknown tool: {name}")
        if not isinstance(args, dict):
            return _err(msg_id, -32602, "Tool arguments must be an object")
        try:
            data = tool["_handler"](args)
            return _ok(msg_id, {"content": [{"type": "text", "text": json.dumps(data, indent=2, ensure_ascii=False)}], "isError": False})
        except Exception as exc:
            return _ok(msg_id, {"content": [{"type": "text", "text": json.dumps({"error": str(exc)}, ensure_ascii=False)}], "isError": True})
    if method == "resources/list":
        return _ok(msg_id, {"resources": mcp_ops.list_resources()})
    if method == "resources/read":
        try:
            return _ok(msg_id, {"contents": [mcp_ops.read_resource(str(params.get("uri") or ""))]})
        except Exception as exc:
            return _err(msg_id, -32602, str(exc))
    return _err(msg_id, -32601, f"Method not found: {method}")


def _send(payload: dict[str, Any]) -> None:
    _PROTO_OUT.write(json.dumps(payload, ensure_ascii=False) + "\n")
    _PROTO_OUT.flush()


def _run_proxy_loop(url: str, token: str) -> None:
    """Forwards stdio JSON-RPC messages to a live HTTP MCP server (Blender-style bridge)."""
    headers = {"Content-Type": "application/json", "Accept": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    for raw_line in sys.stdin:
        line = raw_line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError as exc:
            _send(_err(None, -32700, f"Parse error: {exc.msg}"))
            continue
        req = urllib.request.Request(url, data=json.dumps(msg).encode("utf-8"), headers=headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=120) as resp:
                if resp.status == 202:
                    continue
                body = resp.read().decode("utf-8").strip()
                if body:
                    _send(json.loads(body))
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")[:200]
            if isinstance(msg, dict) and msg.get("id") is not None:
                _send(_err(msg.get("id"), -32603, f"HTTP {exc.code}: {detail}"))
        except Exception as exc:
            if isinstance(msg, dict) and msg.get("id") is not None:
                _send(_err(msg.get("id"), -32603, f"Bridge error: {exc}"))


def _run_stdio_loop() -> None:
    for raw_line in sys.stdin:
        line = raw_line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError as exc:
            _send(_err(None, -32700, f"Parse error: {exc.msg}"))
            continue
        if not isinstance(msg, dict):
            _send(_err(None, -32600, "Invalid Request: expected JSON object"))
            continue
        try:
            resp = dispatch_message(msg)
            if resp is not None:
                _send(resp)
        except Exception as exc:
            _send(_err(msg.get("id"), -32603, f"Internal error: {exc}"))


def main() -> None:
    parser = argparse.ArgumentParser(description="AIKISS: WORKSPACE MCP stdio server / HTTP bridge.")
    parser.add_argument("--connect", default="", help="Proxy stdio JSON-RPC to a live HTTP MCP endpoint (e.g. http://127.0.0.1:8765/mcp).")
    parser.add_argument("--token", default="", help="Bearer token for --connect (defaults to AIKISS_MCP_TOKEN).")
    args = parser.parse_args()
    if args.connect:
        _run_proxy_loop(args.connect.strip(), args.token or os.getenv("AIKISS_MCP_TOKEN", ""))
    else:
        _run_stdio_loop()


if __name__ == "__main__":
    main()
