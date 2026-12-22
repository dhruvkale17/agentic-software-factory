#!/usr/bin/env python3
"""Standalone zero-dependency HTTP + SSE server for Software Factory Monitor."""

from __future__ import annotations

import argparse
import json
import time
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from factory_snapshot import build_snapshot, register_workspace


PLUGIN_ROOT = Path(__file__).resolve().parent.parent
UI_HTML_PATH = PLUGIN_ROOT / "ui" / "monitor.html"


def make_handler(default_workspace: str | None, data_dir: Path | None):
    class MonitorHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format: str, *args) -> None:  # noqa: A002
            return

        def _send_bytes(self, status: int, content_type: str, body: bytes) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            qs = parse_qs(parsed.query)
            ws = (qs.get("workspace") or [default_workspace or ""])[0] or None
            branch = (qs.get("branch") or [""])[0] or None

            if parsed.path in {"/", "/index.html"}:
                html = UI_HTML_PATH.read_bytes() if UI_HTML_PATH.is_file() else b"<h3>monitor.html missing</h3>"
                self._send_bytes(HTTPStatus.OK, "text/html; charset=utf-8", html)
                return

            if parsed.path == "/api/snapshot":
                snap = build_snapshot(data_dir, workspace_path=ws, selected_branch=branch)
                payload = json.dumps(snap).encode("utf-8")
                self._send_bytes(HTTPStatus.OK, "application/json; charset=utf-8", payload)
                return

            if parsed.path == "/api/events":
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Cache-Control", "no-cache")
                self.send_header("Connection", "keep-alive")
                self.end_headers()

                last_sig = ""
                try:
                    while True:
                        snap = build_snapshot(data_dir, workspace_path=ws, selected_branch=branch)
                        nodes = snap["state"].get("nodes") or {}
                        sig = json.dumps(
                            {
                                "u": snap["state"].get("updated_at"),
                                "p": snap["state"].get("phase"),
                                "sm": (nodes.get("staging_merge") or {}).get("status"),
                                "tc": (nodes.get("trunk_check") or {}).get("status"),
                                "e": len(snap["recent_events"]),
                                "b": snap["branch_diff"].get("branch"),
                                "bu": snap.get("backlog", {}).get("updated_at"),
                                "bc": [s.get("column") for s in snap.get("backlog", {}).get("stories", [])],
                                "ua": bool((snap.get("usage") or {}).get("available")),
                                "uf": ((snap.get("usage") or {}).get("totals") or {}).get("fresh_burn", 0),
                                "ut": ((snap.get("usage") or {}).get("totals") or {}).get("total_context", 0),
                                "un": ((snap.get("usage") or {}).get("totals") or {}).get("turns", 0),
                            },
                            sort_keys=True,
                        )
                        if sig != last_sig:
                            last_sig = sig
                            msg = f"event: snapshot\ndata: {json.dumps(snap)}\n\n".encode("utf-8")
                            self.wfile.write(msg)
                            self.wfile.flush()
                        else:
                            self.wfile.write(b": heartbeat\n\n")
                            self.wfile.flush()
                        time.sleep(1.2)
                except (BrokenPipeError, ConnectionResetError, OSError):
                    return

            self._send_bytes(HTTPStatus.NOT_FOUND, "text/plain; charset=utf-8", b"Not Found")

    return MonitorHandler


def main() -> int:
    parser = argparse.ArgumentParser(description="Software Factory Web Monitor (SSE)")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=4800)
    parser.add_argument("--workspace", default="", help="Default workspace path to monitor")
    parser.add_argument("--data-dir", default="", help="Optional plugin data dir for workspace registry")
    args = parser.parse_args()

    data_dir = Path(args.data_dir).expanduser().resolve() if args.data_dir else None
    ws = str(Path(args.workspace).expanduser().resolve()) if args.workspace else None
    if ws:
        register_workspace(data_dir, ws)

    server = ThreadingHTTPServer((args.host, args.port), make_handler(ws, data_dir))
    print(f"Software Factory Monitor listening on http://{args.host}:{args.port} (workspace={ws or 'auto'})", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
