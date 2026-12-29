# Software Factory — Contributor & QA Operational Guide

- **Project & Stack:** Zero-dependency Python 3.10+ & Vanilla JS/HTML Antigravity Plugin (MCP App JSON-RPC 2.0 stdio server, SSE web dashboard, protojson lifecycle hooks, skills, rules, and 4 role-isolated subagents).
- **Verify Command:** `python3 -m py_compile bin/*.py scripts/*.py && python3 -c 'import ast, pathlib; p = pathlib.Path("skills/factory-sprint/scripts/factory_pipeline.py"); compile(p.read_text(), str(p), "exec", flags=ast.PyCF_ALLOW_TOP_LEVEL_AWAIT)'`
- **Test Command:** `python3 -m unittest discover -s tests -v`
- **Shared Hotspots (Phase 0 Only):** `AGENTS.md`, `plugin.json`, `.gitignore`, `LICENSE`

## Domain, Portability & Security Guardrails
1. **Zero External Dependencies:** Stdlib Python 3 only (`json`, `subprocess`, `http.server`, `pathlib`, `re`, `unittest`); single self-contained `ui/monitor.html` bundle.
2. **Zero Personal Machine Paths:** Never hardcode `/Users/<username>` or `/home/<username>` anywhere in code, docs, or tests; use `~`, `$HOME`, `${PLUGIN_ROOT}`, or relative paths.
3. **Strict Hook Protojson Contract:** `PreToolUse` outputs `{"decision": "allow" | "deny", ...}`, `PostToolUse` outputs `{}`, and `Stop` outputs `{"decision": "allow"}` (exit code 0 by default).
4. **11-Node Schema & Legacy 9-Node Compatibility:** Snapshot builders must emit all 11 v2 nodes (`orchestrator`, `foundation`, `worker_1..3`, `staging_merge`, `verifier`, `tester`, `evaluator`, `merge_gate`, `trunk_check`) while gracefully backfilling legacy 9-node `.factory/state.json` files.
5. **Token Telemetry Privacy:** transcript paths live only in `.factory/usage_sessions.json`, and the lifecycle hook skips writing `.factory/usage_sessions.json` inside a Git repo unless it is gitignored; snapshots, `state.json`, and `token_ledger.json` contain counts and conversation IDs only, never absolute paths. Usage failures must never break a hook or snapshot (fail soft, `usage.available=false`).
