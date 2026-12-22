#!/usr/bin/env python3
"""Zero-dependency Python 3 stdio JSON-RPC 2.0 MCP server for Software Factory Monitor."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from factory_snapshot import build_snapshot, register_workspace, update_state_file


PLUGIN_ROOT = Path(__file__).resolve().parent.parent
UI_HTML_PATH = PLUGIN_ROOT / "ui" / "monitor.html"
APP_URI = "ui://factory/monitor-v2.html"


def _send(msg: dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(msg, separators=(",", ":")) + "\n")
    sys.stdout.flush()


def _ok(req_id: Any, result: Any) -> None:
    _send({"jsonrpc": "2.0", "id": req_id, "result": result})


def _err(req_id: Any, code: int, message: str) -> None:
    _send({"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}})


def _read_ui_html() -> str:
    if UI_HTML_PATH.is_file():
        return UI_HTML_PATH.read_text(encoding="utf-8")
    return "<!doctype html><html><body><h3>Factory Monitor UI not built yet.</h3></body></html>"


def _tool_definitions() -> list[dict[str, Any]]:
    return [
        {
            "name": "open_factory_monitor",
            "title": "Factory Monitor",
            "description": (
                "Open the live n8n-style Software Factory Monitor UI showing the 3-Gear status, "
                "parallel worker branches, Verifier/Tester/Evaluator gates, and git diffs."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "workspace_path": {
                        "type": "string",
                        "description": "Optional repository root path containing .factory/state.json.",
                    },
                    "selected_branch": {
                        "type": "string",
                        "description": "Optional git branch to preview in the inspector.",
                    },
                },
            },
            "_meta": {
                "ui": {"resourceUri": APP_URI},
                "com.google.antigravity/ui": {
                    "entrypoints": [
                        {"type": "aux_pane", "title": "Factory Monitor", "hideFloatingComposer": True},
                        {"type": "global", "title": "Software Factory"},
                    ]
                },
            },
        },
        {
            "name": "get_factory_snapshot",
            "title": "Get Factory Snapshot",
            "description": "App-only polling endpoint returning live .factory/state.json, events.jsonl, and git diffs.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "workspace_path": {"type": "string"},
                    "selected_branch": {"type": "string"},
                    "event_limit": {"type": "integer"},
                },
            },
            "_meta": {"ui": {"visibility": ["app"]}},
        },
        {
            "name": "update_factory_state",
            "title": "Update Factory State",
            "description": (
                "Atomically update <workspace>/.factory/state.json at a sprint phase transition "
                "and register the workspace for Factory Monitor auto-discovery."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "workspace_path": {
                        "type": "string",
                        "description": "Absolute path to the workspace repository root.",
                    },
                    "patch": {
                        "type": "object",
                        "description": (
                            "Partial or full state.json fields to deep-merge, plus optional "
                            "'story_updates' (map of story ID -> fields) and 'tech_debt_notes' "
                            "(list of strings appended to .factory/backlog.json)."
                        ),
                    },
                },
                "required": ["workspace_path", "patch"],
            },
            "_meta": {"ui": {"visibility": ["model"]}},
        },
    ]


def handle_request(req: dict[str, Any], data_dir: Path | None) -> None:
    req_id = req.get("id")
    method = req.get("method", "")
    params = req.get("params") if isinstance(req.get("params"), dict) else {}

    # Ignore notifications (no id)
    if req_id is None:
        return

    if method == "initialize":
        proto = str(params.get("protocolVersion") or "2025-03-26")
        _ok(
            req_id,
            {
                "protocolVersion": proto,
                "capabilities": {
                    "tools": {"listChanged": False},
                    "resources": {"subscribe": False, "listChanged": False},
                },
                "serverInfo": {"name": "software-factory-monitor", "version": "2.0.0"},
            },
        )
        return

    if method == "ping":
        _ok(req_id, {})
        return

    if method == "resources/list":
        _ok(
            req_id,
            {
                "resources": [
                    {
                        "uri": APP_URI,
                        "name": "Factory Monitor",
                        "description": "Live n8n-style DAG and inspector for Software Factory sprints.",
                        "mimeType": "text/html;profile=mcp-app",
                        "_meta": {"ui": {"prefersBorder": False}},
                    }
                ]
            },
        )
        return

    if method == "resources/read":
        uri = params.get("uri")
        if uri != APP_URI:
            _err(req_id, -32602, f"Unknown resource URI: {uri}")
            return
        _ok(
            req_id,
            {
                "contents": [
                    {
                        "uri": APP_URI,
                        "mimeType": "text/html;profile=mcp-app",
                        "text": _read_ui_html(),
                        "_meta": {"ui": {"prefersBorder": False}},
                    }
                ]
            },
        )
        return

    if method == "tools/list":
        _ok(req_id, {"tools": _tool_definitions()})
        return

    if method == "tools/call":
        name = params.get("name")
        args = params.get("arguments") if isinstance(params.get("arguments"), dict) else {}

        if name in {"open_factory_monitor", "get_factory_snapshot"}:
            ws = args.get("workspace_path")
            if isinstance(ws, str) and ws.strip():
                register_workspace(data_dir, ws.strip())
            snap = build_snapshot(
                data_dir,
                workspace_path=ws if isinstance(ws, str) and ws.strip() else None,
                selected_branch=args.get("selected_branch") if isinstance(args.get("selected_branch"), str) else None,
                event_limit=int(args.get("event_limit") or 80),
            )
            st = snap["state"]
            summary = (
                f"Factory Monitor ({snap['workspace'] or 'idle'}): "
                f"[{st.get('gear', 'FACTORY')}] Phase={st.get('phase', 'IDLE')} | "
                f"Sprint={st.get('sprint_id', '001')} | Retries={st.get('retry_count', 0)}/{st.get('max_retries', 2)}"
            )
            _ok(
                req_id,
                {
                    "content": [{"type": "text", "text": summary}],
                    "structuredContent": snap,
                    "isError": False,
                },
            )
            return

        if name == "update_factory_state":
            ws = args.get("workspace_path")
            patch = args.get("patch")
            if not isinstance(ws, str) or not ws.strip() or not isinstance(patch, dict):
                _ok(
                    req_id,
                    {
                        "content": [{"type": "text", "text": "workspace_path (string) and patch (object) are required."}],
                        "isError": True,
                    },
                )
                return
            updated = update_state_file(data_dir, ws.strip(), patch)
            _ok(
                req_id,
                {
                    "content": [
                        {
                            "type": "text",
                            "text": f"Updated {ws}/.factory/state.json -> phase={updated.get('phase')}, sprint={updated.get('sprint_id')}",
                        }
                    ],
                    "structuredContent": updated,
                    "isError": False,
                },
            )
            return

        _err(req_id, -32601, f"Unknown tool: {name}")
        return

    _err(req_id, -32601, f"Method not found: {method}")


def main() -> int:
    parser = argparse.ArgumentParser(description="Software Factory MCP App Server")
    parser.add_argument("--data-dir", default="", help="Persistent plugin data directory")
    args = parser.parse_args()
    data_dir = Path(args.data_dir).expanduser().resolve() if args.data_dir else None

    for raw_line in sys.stdin:
        line = raw_line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except json.JSONDecodeError as exc:
            _err(None, -32700, f"Parse error: {exc}")
            continue
        if isinstance(req, dict):
            try:
                handle_request(req, data_dir)
            except Exception as exc:
                _err(req.get("id"), -32603, f"Internal error: {exc}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
