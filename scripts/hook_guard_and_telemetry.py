#!/usr/bin/env python3
"""Antigravity Software Factory hook: PreToolUse safety guard + live telemetry.

Follows Antigravity's protojson hook contract by default:
- PreToolUse allow: exit 0 + stdout '{"decision": "allow"}'
- PreToolUse deny:  exit 0 + stdout '{"decision": "deny", "reason": "..."}'
- PostToolUse:      exit 0 + stdout '{}'
- Stop:             exit 0 + stdout '{"decision": "allow"}'

Pass --strict-exit for CLI smoke tests or runners that expect exit code 2 + stderr on deny.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse


MAX_EVENT_LINES = 2000
TRIM_KEEP_LINES = 1500

_GIT_CMD_PREFIX = r"\bgit\b(?:\s+-C\s+(?:\"[^\"]*\"|'[^']*'|\S+))*"

DESTRUCTIVE_GIT_PATTERNS = [
    (re.compile(_GIT_CMD_PREFIX + r"\s+push\b[^\n]*(?:--force(?:-with-lease)?|\s-f\b)", re.IGNORECASE),
     "Blocked destructive command: force-pushing (`git push --force` / `-f`) is forbidden by Software Factory policy. "
     "To persist a local worker branch into the main repo, use 'git -C <main_repo> fetch <worker_dir> <branch>:<branch>' instead of force-pushing."),
    (re.compile(_GIT_CMD_PREFIX + r"\s+branch\s+-D\s+main\b"),
     "Blocked destructive command: deleting `main` branch is forbidden."),
]

RESET_HARD_RE = re.compile(_GIT_CMD_PREFIX + r"\s+reset\s+--hard\b", re.IGNORECASE)
HOLDOUT_PATH_RE = re.compile(r"(?:^|[/\\\s'\"`])\.factory/holdouts(?:/|\\|\b)", re.IGNORECASE)
WORKER_BRANCH_RE = re.compile(r"^factory/[^/]+-w\d+(?:-|$)")


def _extract_strings(obj: Any) -> list[str]:
    out: list[str] = []
    if isinstance(obj, str):
        out.append(obj)
    elif isinstance(obj, dict):
        for v in obj.values():
            out.extend(_extract_strings(v))
    elif isinstance(obj, list):
        for v in obj:
            out.extend(_extract_strings(v))
    return out


def _find_workspace_root(payload: dict[str, Any]) -> Path | None:
    candidates: list[Path] = []
    cwd = payload.get("cwd")
    if isinstance(cwd, str) and cwd:
        candidates.append(Path(cwd))
    ws_paths = payload.get("workspacePaths")
    if isinstance(ws_paths, list):
        for p in ws_paths:
            if isinstance(p, str) and p:
                candidates.append(Path(p))

    for base in candidates:
        cur = base.resolve()
        for parent in [cur, *cur.parents]:
            if (parent / ".factory").is_dir() or (parent / ".git").exists():
                return parent
    return candidates[0].resolve() if candidates else None


def _current_git_branch(root: Path | None) -> str:
    if not root:
        return ""
    git_head = root / ".git" / "HEAD"
    if git_head.is_file():
        try:
            text = git_head.read_text(encoding="utf-8").strip()
            if text.startswith("ref: refs/heads/"):
                return text[len("ref: refs/heads/"):]
            return text[:12]
        except OSError:
            pass
    try:
        res = subprocess.run(
            ["git", "-C", str(root), "rev-parse", "--abbrev-ref", "HEAD"],
            capture_output=True,
            text=True,
            timeout=1.5,
        )
        if res.returncode == 0:
            return res.stdout.strip()
    except Exception:
        pass
    return ""


def _infer_node(branch: str, root: Path | None = None, state_data: dict[str, Any] | None = None) -> str:
    env_node = os.environ.get("FACTORY_NODE", "").strip()
    if env_node:
        return env_node
    m = re.search(r"-w([1-3])(?:-|$)", branch)
    if m:
        return f"worker_{m.group(1)}"
    phase = _active_phase(root, state_data)
    if phase == "FOUNDATION":
        return "foundation"
    if phase == "INTEGRATION":
        return "staging_merge"
    if phase in {"POST_MERGE_REGRESSION", "TRUNK_CHECK"}:
        return "trunk_check"
    if phase == "EVALUATION":
        return "evaluator"
    if phase == "REWORK":
        return "staging_merge"
    role = os.environ.get("FACTORY_ROLE", "").strip().lower()
    if role in {"worker", "verifier", "tester", "evaluator", "foundation", "staging_merge", "trunk_check"}:
        return role
    if branch.endswith("-staging"):
        return "staging_merge"
    return "orchestrator"


def _extract_target(tool_name: str, args: dict[str, Any]) -> str:
    for key in ("Path", "path", "file_path", "CommandLine", "command", "Query", "query"):
        val = args.get(key)
        if isinstance(val, str) and val.strip():
            snippet = " ".join(val.strip().split())
            return snippet[:140]
    for s in _extract_strings(args):
        if s.strip():
            return " ".join(s.strip().split())[:140]
    return tool_name


def _emit_telemetry(
    root: Path | None,
    event_name: str,
    branch: str,
    tool_name: str,
    target: str,
    status: str,
    state_data: dict[str, Any] | None = None,
) -> None:
    if not root:
        return
    factory_dir = root / ".factory"
    if not factory_dir.is_dir():
        return

    events_file = factory_dir / "events.jsonl"
    record = {
        "ts": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "event": event_name,
        "node": _infer_node(branch, root, state_data),
        "branch": branch or "unknown",
        "tool": tool_name or event_name,
        "target": target,
        "status": status,
    }
    try:
        with events_file.open("a", encoding="utf-8") as f:
            f.write(json.dumps(record, separators=(",", ":")) + "\n")

        # Bound events.jsonl without scanning huge files on every single call
        if events_file.stat().st_size > 256 * 1024:
            lines = events_file.read_text(encoding="utf-8", errors="replace").splitlines()
            if len(lines) > MAX_EVENT_LINES:
                trimmed = "\n".join(lines[-TRIM_KEEP_LINES:]) + "\n"
                events_file.write_text(trimmed, encoding="utf-8")
    except OSError:
        pass


def _read_active_state(root: Path | None) -> dict[str, Any]:
    if not root:
        return {}
    state_file = root / ".factory" / "state.json"
    if not state_file.is_file():
        return {}
    try:
        data = json.loads(state_file.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return data
    except Exception:
        pass
    return {}


def _active_phase(root: Path | None, state_data: dict[str, Any] | None = None) -> str:
    state = state_data if isinstance(state_data, dict) else _read_active_state(root)
    return str(state.get("phase") or "").strip().upper()


_GITIGNORE_FACTORY_ENTRIES = frozenset({
    ".factory/",
    ".factory",
    "/.factory/",
    "/.factory",
    ".factory/usage_sessions.json",
    "/.factory/usage_sessions.json",
    "usage_sessions.json",
})


def _is_usage_registry_ignored(root: Path) -> bool:
    """Return True if safe to write .factory/usage_sessions.json (non-Git dir or gitignored)."""
    if not (root / ".git").exists():
        return True

    gitignore_file = root / ".gitignore"
    if gitignore_file.is_file():
        try:
            matched_ignore = False
            has_negation = False
            for raw_line in gitignore_file.read_text(encoding="utf-8", errors="replace").splitlines():
                line = raw_line.strip()
                if not line or line.startswith("#"):
                    continue
                if line.startswith("!"):
                    has_negation = True
                    continue
                if line in _GITIGNORE_FACTORY_ENTRIES:
                    matched_ignore = True
            if matched_ignore and not has_negation:
                return True
        except OSError:
            pass

    try:
        res = subprocess.run(
            ["git", "-C", str(root), "check-ignore", "-q", ".factory/usage_sessions.json"],
            capture_output=True,
            timeout=1.5,
        )
        return res.returncode == 0
    except Exception:
        return False


def _normalize_transcript_path(raw: Any) -> str:
    if not isinstance(raw, str):
        return ""
    s = raw.strip()
    if s.startswith("file://"):
        try:
            return unquote(urlparse(s).path)
        except Exception:
            return s
    return s


def _update_usage_session(
    root: Path | None,
    payload: dict[str, Any],
    branch: str,
    state_data: dict[str, Any] | None = None,
) -> None:
    if not root:
        return
    factory_dir = root / ".factory"
    if not factory_dir.is_dir():
        return
    conv_id = str(payload.get("conversationId") or payload.get("conversation_id") or "").strip()
    if not conv_id:
        return
    if not _is_usage_registry_ignored(root):
        return

    try:
        state = state_data if isinstance(state_data, dict) else _read_active_state(root)
        phase = str(state.get("phase") or "").strip().upper()
        sprint_id = str(state.get("sprint_id") or "").strip()
        try:
            retry_count = max(0, int(state.get("retry_count") or 0))
        except (TypeError, ValueError):
            retry_count = 0

        node = _infer_node(branch, root, state)
        model = str(payload.get("modelName") or payload.get("model") or "").strip()
        transcript_path = _normalize_transcript_path(
            payload.get("transcriptPath") or payload.get("transcript_path") or ""
        )
        ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

        reg_file = factory_dir / "usage_sessions.json"
        sessions: dict[str, Any] = {}
        if reg_file.is_file():
            try:
                loaded = json.loads(reg_file.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    sessions = loaded
            except Exception:
                sessions = {}

        existing = sessions.get(conv_id)
        if isinstance(existing, dict):
            entry = dict(existing)
            entry["first_seen"] = str(existing.get("first_seen") or ts)
            entry["last_seen"] = ts
            if transcript_path:
                entry["transcript_path"] = transcript_path
            elif not isinstance(entry.get("transcript_path"), str):
                entry["transcript_path"] = ""
            if model:
                entry["model"] = model
            elif not isinstance(entry.get("model"), str):
                entry["model"] = ""
            # Preserve session-start sprint/phase/retry_count for accurate attempt attribution
            if not str(entry.get("sprint_id") or "").strip() and sprint_id:
                entry["sprint_id"] = sprint_id
            elif "sprint_id" not in entry:
                entry["sprint_id"] = sprint_id
            if not str(entry.get("phase") or "").strip() and phase:
                entry["phase"] = phase
            elif "phase" not in entry:
                entry["phase"] = phase
            if "retry_count" not in entry:
                entry["retry_count"] = retry_count
            else:
                try:
                    entry["retry_count"] = max(0, int(entry.get("retry_count") or 0))
                except (TypeError, ValueError):
                    entry["retry_count"] = retry_count
            existing_node = str(entry.get("node") or "").strip()
            if (not existing_node or existing_node == "orchestrator") and node:
                entry["node"] = node
            elif not existing_node:
                entry["node"] = node
            existing_branch = str(entry.get("branch") or "").strip()
            if not existing_branch and branch:
                entry["branch"] = branch
            elif "branch" not in entry:
                entry["branch"] = branch
        else:
            entry = {
                "transcript_path": transcript_path,
                "model": model,
                "sprint_id": sprint_id,
                "phase": phase,
                "retry_count": retry_count,
                "node": node,
                "branch": branch,
                "first_seen": ts,
                "last_seen": ts,
            }

        sessions[conv_id] = entry
        tmp_file = factory_dir / f"usage_sessions.json.{os.getpid()}.tmp"
        try:
            tmp_file.write_text(json.dumps(sessions, indent=2) + "\n", encoding="utf-8")
            tmp_file.replace(reg_file)
        except OSError:
            try:
                tmp_file.unlink(missing_ok=True)
            except OSError:
                pass
    except Exception:
        pass


def _check_pre_tool_guard(
    tool_name: str,
    args: dict[str, Any],
    branch: str,
    root: Path | None = None,
    state_data: dict[str, Any] | None = None,
) -> str | None:
    all_strings = _extract_strings(args)
    joined = "\n".join(all_strings)

    # 1. Destructive Git guards (primarily for shell execution)
    if tool_name in {"run_command", "bash", "shell"} or "CommandLine" in args or "command" in args:
        cmd_text = str(args.get("CommandLine") or args.get("command") or joined)
        for pattern, msg in DESTRUCTIVE_GIT_PATTERNS:
            if pattern.search(cmd_text):
                return msg
        if RESET_HARD_RE.search(cmd_text):
            if branch == "main" or re.search(r"\bmain\b", cmd_text):
                return "Blocked destructive command: `git reset --hard` on `main` is forbidden by Software Factory policy."

    # 2. Blind Holdouts protection for file/shell tools in worker contexts
    role = os.environ.get("FACTORY_ROLE", "").strip().lower()
    phase = _active_phase(root, state_data)
    is_worker_context = (
        role == "worker"
        or bool(WORKER_BRANCH_RE.match(branch))
        or (phase in {"FOUNDATION", "WORKERS", "REWORK"} and role not in {"tester", "orchestrator"})
    )
    is_file_or_shell_tool = tool_name in {
        "read_file", "edit_file", "write_file", "run_command", "bash", "shell",
        "list_dir", "find_by_name", "grep_search", "view_file", "replace_file_content",
    } or any(k in args for k in ("Path", "path", "file_path", "CommandLine", "command"))
    if is_worker_context and is_file_or_shell_tool:
        if any(HOLDOUT_PATH_RE.search(s) for s in all_strings):
            return (
                "Blocked blind-holdout access: Workers (`FACTORY_ROLE=worker`, `factory/*-w*` branch, "
                "or active FOUNDATION/WORKERS/REWORK phase) must never read, list, or modify `.factory/holdouts/`."
            )

    return None


def main() -> int:
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--strict-exit", action="store_true", help="Exit 2 and write stderr when PreToolUse denies.")
    known_args, _ = parser.parse_known_args()

    raw = sys.stdin.read().strip()
    payload: dict[str, Any] = {}
    if raw:
        try:
            loaded = json.loads(raw)
            if isinstance(loaded, dict):
                payload = loaded
        except json.JSONDecodeError:
            payload = {}

    event_name = str(payload.get("hookEventName") or os.environ.get("HOOK_EVENT_NAME") or "PreToolUse")
    tool_call = payload.get("toolCall") if isinstance(payload.get("toolCall"), dict) else {}
    tool_name = str(tool_call.get("name") or payload.get("tool_name") or "")
    tool_args = tool_call.get("args") if isinstance(tool_call.get("args"), dict) else (
        payload.get("tool_input") if isinstance(payload.get("tool_input"), dict) else {}
    )

    root = _find_workspace_root(payload)
    state_data = _read_active_state(root)
    branch = _current_git_branch(root)
    target = _extract_target(tool_name, tool_args)
    _update_usage_session(root, payload, branch, state_data=state_data)

    if event_name == "PreToolUse":
        deny_reason = _check_pre_tool_guard(tool_name, tool_args, branch, root, state_data=state_data)
        if deny_reason:
            _emit_telemetry(root, "PreToolUse", branch, tool_name, target, "DENY", state_data=state_data)
            sys.stdout.write(json.dumps({"decision": "deny", "reason": deny_reason}) + "\n")
            if known_args.strict_exit:
                sys.stderr.write(deny_reason + "\n")
                return 2
            return 0

        _emit_telemetry(root, "PreToolUse", branch, tool_name, target, "RUN", state_data=state_data)
        sys.stdout.write(json.dumps({"decision": "allow"}) + "\n")
        return 0

    if event_name == "PostToolUse":
        has_err = bool(payload.get("error"))
        _emit_telemetry(root, "PostToolUse", branch, tool_name, target, "ERR" if has_err else "OK", state_data=state_data)
        sys.stdout.write("{}\n")
        return 0

    if event_name == "Stop":
        reason = str(payload.get("terminationReason") or "STOP")
        has_err = bool(payload.get("error")) or reason == "ERROR"
        _emit_telemetry(root, "Stop", branch, "Stop", reason, "ERR" if has_err else "OK", state_data=state_data)
        sys.stdout.write(json.dumps({"decision": "allow"}) + "\n")
        return 0

    sys.stdout.write("{}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
