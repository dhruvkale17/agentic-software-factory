"""Shared state, workspace discovery, and Git inspection helpers for Factory Monitor."""

from __future__ import annotations

import copy
import json
import os
import re
import subprocess
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse


MAX_DIFF_CHARS = 16000
RUNNING_RECENCY_SECONDS = 120.0
MAX_TRANSCRIPT_CACHE_ENTRIES = 256

DAG_NODES_META: list[tuple[str, str, str]] = [
    ("orchestrator", "1. Spec & Slice Plan", "Stage 1"),
    ("foundation", "2. Shared Foundation", "Stage 2"),
    ("worker_1", "3A. Feature Slice 1", "Stage 3"),
    ("worker_2", "3B. Feature Slice 2", "Stage 3"),
    ("worker_3", "3C. Feature Slice 3", "Stage 3"),
    ("staging_merge", "4. Staging Merge", "Stage 4"),
    ("verifier", "5A. Build, Lint & Security", "Stage 5"),
    ("tester", "5B. Unit, Holdout & UI Tests", "Stage 5"),
    ("evaluator", "6. Spec & Code Review", "Stage 6"),
    ("merge_gate", "7. Human Merge Gate", "Stage 7"),
    ("trunk_check", "8. Main Trunk Check", "Stage 8"),
]
_DAG_NODE_LABELS = {nid: lbl for nid, lbl, _ in DAG_NODES_META}
_DAG_NODE_STAGES = {nid: stg for nid, _, stg in DAG_NODES_META}
_DAG_NODE_INDEX = {nid: idx for idx, (nid, _, _) in enumerate(DAG_NODES_META)}
_SHARED_STORY_NODES = {
    "orchestrator",
    "verifier",
    "tester",
    "evaluator",
    "trunk_check",
    "staging_merge",
    "merge_gate",
}
_ACTIVITY_ORDER = ("Dev", "Verify", "Test", "Review", "Orchestration")
_DONE_PHASES = {"DONE", "MERGED", "COMPLETED"}
_NODE_DEFAULT_PHASE = {
    "orchestrator": "PLANNING",
    "foundation": "FOUNDATION",
    "worker_1": "WORKERS",
    "worker_2": "WORKERS",
    "worker_3": "WORKERS",
    "staging_merge": "INTEGRATION",
    "verifier": "VERIFY_AND_TEST",
    "tester": "VERIFY_AND_TEST",
    "evaluator": "EVALUATION",
    "merge_gate": "READY_FOR_MERGE",
    "trunk_check": "TRUNK_CHECK",
}
_MODEL_DISPLAY_MAP = {
    "gemini-4-carbon-high": "Carbon (High)",
    "gemini-4-carbon-medium": "Carbon (Medium)",
    "gemini-4-hydrogen-high": "Hydrogen (High)",
    "gemini-4-hydrogen-medium": "Hydrogen (Medium)",
}
_TIER_SUFFIX_MAP = {
    "low": "Low",
    "medium": "Medium",
    "high": "High",
    "xhigh": "XHigh",
    "max": "Max",
    "turbo": "Turbo",
}

_CONV_ID_RE = re.compile(r'"conversationId"\s*:\s*"([^"]+)"')
_LOG_URI_RE = re.compile(r'"logAbsoluteUri"\s*:\s*"([^"]+)"')
_SYS_SENDER_RE = re.compile(r"\bsender=([^\s>]+)", re.IGNORECASE)
_SYS_ERR_ID_RE = re.compile(
    r'with id\s+"([^"]+)".*?(?:encountered an error|RESOURCE_EXHAUSTED|failed to start|\bERROR\b|\bcode 429\b)',
    re.IGNORECASE | re.DOTALL,
)
_BRAIN_CONVERSATION_ID_RE = re.compile(r"[/\\]([0-9a-fA-F]{8}-[0-9a-fA-F-]{27,})[/\\]\.system_generated[/\\]logs[/\\]")
_TRANSCRIPT_CACHE: dict[tuple[str, int, int], dict[str, Any]] = {}


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def default_state(project_name: str = "Project-Agnostic") -> dict[str, Any]:
    return {
        "project": project_name,
        "sprint_id": "001",
        "feature_title": "Idle — Ready for Sprint #01",
        "gear": "FACTORY",
        "phase": "IDLE",
        "retry_count": 0,
        "max_retries": 2,
        "staging_branch": "factory/001-staging",
        "base_branch": "main",
        "updated_at": now_iso(),
        "nodes": {
            "orchestrator": {
                "status": "IDLE",
                "model": "Carbon (Main)",
                "branch": "main",
                "summary": "Waiting for task",
                "owned_paths": [],
                "files_changed": [],
            },
            "foundation": {
                "status": "IDLE",
                "model": "Hydrogen (High)",
                "branch": "factory/001-staging",
                "summary": "Schemas, deps & core interfaces",
                "owned_paths": [],
                "files_changed": [],
            },
            "worker_1": {
                "status": "IDLE",
                "model": "Hydrogen (High)",
                "title": "3A. Feature Slice 1",
                "branch": "",
                "summary": "",
                "owned_paths": [],
                "files_changed": [],
                "diff_stat": "",
            },
            "worker_2": {
                "status": "IDLE",
                "model": "Hydrogen (High)",
                "title": "3B. Feature Slice 2",
                "branch": "",
                "summary": "",
                "owned_paths": [],
                "files_changed": [],
                "diff_stat": "",
            },
            "worker_3": {
                "status": "IDLE",
                "model": "Hydrogen (High)",
                "title": "3C. Feature Slice 3",
                "branch": "",
                "summary": "",
                "owned_paths": [],
                "files_changed": [],
                "diff_stat": "",
            },
            "staging_merge": {
                "status": "IDLE",
                "model": "Git --no-ff",
                "branch": "factory/001-staging",
                "summary": "Combines slice branches into staging",
                "files_changed": [],
            },
            "verifier": {
                "status": "IDLE",
                "model": "Hydrogen (Med)",
                "branch": "factory/001-staging",
                "summary": "",
                "checks": [],
            },
            "tester": {
                "status": "IDLE",
                "model": "Hydrogen (High)",
                "branch": "factory/001-staging",
                "summary": "",
                "unit_passed": 0,
                "unit_total": 0,
                "holdout_passed": 0,
                "holdout_total": 0,
                "checks": [],
            },
            "evaluator": {
                "status": "IDLE",
                "model": "Carbon (Medium)",
                "branch": "factory/001-staging",
                "summary": "",
                "stage1_spec": None,
                "stage2_quality": None,
                "checks": [],
                "non_blocking_notes": [],
            },
            "merge_gate": {
                "status": "IDLE",
                "model": "Human Gate",
                "branch": "factory/001-staging",
                "summary": "Option A: Human Merge Gate",
            },
            "trunk_check": {
                "status": "IDLE",
                "model": "Hydrogen (High)",
                "branch": "main",
                "summary": "Post-merge smoke test & mark Done",
                "checks": [],
            },
        },
    }


def _norm_path(s: str) -> str:
    norm = s.replace("\\", "/").strip()
    while norm.startswith("./"):
        norm = norm[2:]
    return norm.lstrip("/")


def _glob_matches(pattern: str, path: str) -> bool:
    pat = _norm_path(pattern)
    p = _norm_path(path)
    if not pat or not p:
        return False
    if not any(ch in pat for ch in ("*", "?")):
        if pat.endswith("/"):
            return p.startswith(pat)
        return p == pat or p.startswith(pat + "/")

    parts: list[str] = ["^"]
    i = 0
    n = len(pat)
    while i < n:
        if pat.startswith("**/", i):
            parts.append("(?:.+/)?")
            i += 3
        elif pat.startswith("/**", i) and i + 3 == n:
            parts.append("/.+")
            i += 3
        elif pat.startswith("**", i):
            parts.append(".*")
            i += 2
        elif pat[i] == "*":
            parts.append("[^/]*")
            i += 1
        elif pat[i] == "?":
            parts.append("[^/]")
            i += 1
        else:
            parts.append(re.escape(pat[i]))
            i += 1
    parts.append("$")
    return bool(re.match("".join(parts), p))


def check_write_set(owned_paths: list[str], files_changed: list[str]) -> dict[str, Any]:
    clean_owned = [pat for pat in (owned_paths or []) if isinstance(pat, str) and pat.strip()]
    if not clean_owned or not files_changed:
        return {"ok": True, "violations": []}
    violations: list[str] = []
    for f in files_changed:
        if not isinstance(f, str) or not f.strip():
            continue
        if not any(_glob_matches(pat, f) for pat in clean_owned):
            violations.append(f)
    return {"ok": len(violations) == 0, "violations": violations}


def normalize_state(state: dict[str, Any]) -> dict[str, Any]:
    base_nodes = default_state(str(state.get("project") or "Project-Agnostic"))["nodes"]
    raw_nodes = state.get("nodes") if isinstance(state.get("nodes"), dict) else {}
    nodes: dict[str, Any] = {}
    for key, tmpl in base_nodes.items():
        node_val = copy.deepcopy(tmpl)
        if isinstance(raw_nodes.get(key), dict):
            _deep_merge(node_val, raw_nodes[key])
        nodes[key] = node_val
    for key, val in raw_nodes.items():
        if key not in nodes:
            nodes[key] = copy.deepcopy(val)
    state["nodes"] = nodes

    phase = str(state.get("phase") or "IDLE").upper()
    staging_branch = str(state.get("staging_branch") or f"factory/{state.get('sprint_id') or '001'}-staging")
    base_branch = str(state.get("base_branch") or "main")

    staging_merge = nodes["staging_merge"]
    if not str(staging_merge.get("branch") or "").strip() or (
        staging_merge.get("branch") == "factory/001-staging" and staging_branch != "factory/001-staging"
    ):
        staging_merge["branch"] = staging_branch

    verifier = nodes["verifier"]
    tester = nodes["tester"]
    evaluator = nodes["evaluator"]
    merge_gate = nodes["merge_gate"]
    trunk_check = nodes["trunk_check"]

    if not str(trunk_check.get("branch") or "").strip():
        trunk_check["branch"] = base_branch

    # Auto-derive staging_merge ONLY when staging_merge.status == "IDLE"
    if str(staging_merge.get("status") or "IDLE").upper() == "IDLE":
        downstream_active = any(
            str(n.get("status") or "IDLE").upper() in {"LIVE", "PASS", "FAIL", "READY"}
            for n in (verifier, tester, evaluator, merge_gate)
        )
        if phase == "INTEGRATION":
            staging_merge["status"] = "LIVE"
            staging_merge["summary"] = "Merging slice branches (--no-ff)"
        elif (
            phase
            in {
                "VERIFY_AND_TEST",
                "EVALUATION",
                "REWORK",
                "READY_FOR_MERGE",
                "READY_FOR_HUMAN_MERGE",
                "POST_MERGE_REGRESSION",
                "TRUNK_CHECK",
                "MERGED",
                "DONE",
                "COMPLETED",
            }
            or downstream_active
        ):
            staging_merge["status"] = "PASS"
            cur_sm_summary = str(staging_merge.get("summary") or "").strip()
            if not cur_sm_summary or cur_sm_summary == "Combines slice branches into staging":
                staging_merge["summary"] = "Merged active feature slices into staging"

    # Mark unused IDLE workers as SKIPPED once past WORKERS phase
    if phase not in {"IDLE", "PLANNING", "FOUNDATION", "WORKERS"}:
        for wk in ("worker_1", "worker_2", "worker_3"):
            w = nodes[wk]
            if (
                str(w.get("status") or "IDLE").upper() == "IDLE"
                and not str(w.get("branch") or "").strip()
                and not (w.get("files_changed") or [])
            ):
                w["status"] = "SKIPPED"
                if not str(w.get("summary") or "").strip():
                    w["summary"] = "Not needed in this sprint"

    # Auto-derive trunk_check ONLY when trunk_check.status == "IDLE"
    if str(trunk_check.get("status") or "IDLE").upper() == "IDLE":
        if phase in {"POST_MERGE_REGRESSION", "TRUNK_CHECK"}:
            trunk_check["status"] = "LIVE"
            trunk_check["summary"] = "Running post-merge regression on main"
            if (
                phase == "POST_MERGE_REGRESSION"
                and str(tester.get("branch") or "") == "main"
                and str(tester.get("status") or "").upper() == "LIVE"
            ):
                if tester.get("checks"):
                    trunk_check["checks"] = copy.deepcopy(tester["checks"])
                if tester.get("summary"):
                    trunk_check["summary"] = str(tester["summary"])
                tester["status"] = "PASS"
        elif phase in {"MERGED", "DONE", "COMPLETED"}:
            trunk_check["status"] = "PASS"
            cur_tc_summary = str(trunk_check.get("summary") or "").strip()
            if not cur_tc_summary or cur_tc_summary == "Post-merge smoke test & mark Done":
                trunk_check["summary"] = "Verified on main — Sprint Done"

    for node in nodes.values():
        if isinstance(node, dict):
            ws_res = check_write_set(node.get("owned_paths") or [], node.get("files_changed") or [])
            node["boundary_ok"] = ws_res["ok"]
            node["boundary_violations"] = ws_res["violations"]

    return state


def _registry_paths(data_dir: Path | None) -> list[Path]:
    paths: list[Path] = []
    if data_dir:
        paths.append(data_dir / "workspaces.json")
    paths.append(Path.home() / ".factory_workspaces.json")
    return paths


def _read_registry(path: Path) -> list[str]:
    if not path.is_file():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, list):
            return [str(p) for p in data if isinstance(p, str)]
        if isinstance(data, dict) and isinstance(data.get("workspaces"), list):
            return [str(p) for p in data["workspaces"] if isinstance(p, str)]
    except Exception:
        pass
    return []


def register_workspace(data_dir: Path | None, workspace_path: str) -> None:
    resolved = str(Path(workspace_path).expanduser().resolve())
    for reg_path in _registry_paths(data_dir):
        try:
            reg_path.parent.mkdir(parents=True, exist_ok=True)
            existing = _read_registry(reg_path)
            updated = [resolved] + [p for p in existing if p != resolved]
            reg_path.write_text(json.dumps({"workspaces": updated[:25]}, indent=2) + "\n", encoding="utf-8")
        except OSError:
            pass


def discover_workspaces(data_dir: Path | None, explicit_workspace: str | None = None) -> list[dict[str, Any]]:
    candidates: list[str] = []
    if explicit_workspace:
        candidates.append(explicit_workspace)
    for reg_path in _registry_paths(data_dir):
        candidates.extend(_read_registry(reg_path))
    cwd = os.getcwd()
    if (Path(cwd) / ".factory").is_dir():
        candidates.append(cwd)

    seen: set[str] = set()
    entries: list[dict[str, Any]] = []
    for raw in candidates:
        try:
            p = Path(raw).expanduser().resolve()
        except OSError:
            continue
        key = str(p)
        if key in seen or not p.is_dir():
            continue
        seen.add(key)
        state_file = p / ".factory" / "state.json"
        if not state_file.is_file() and key != str(Path(explicit_workspace).expanduser().resolve() if explicit_workspace else ""):
            continue
        mtime = state_file.stat().st_mtime if state_file.is_file() else p.stat().st_mtime
        entries.append({
            "path": key,
            "name": p.name,
            "mtime": mtime,
            "has_state": state_file.is_file(),
        })

    entries.sort(key=lambda item: item["mtime"], reverse=True)
    return entries


def _run_git(repo: Path, *args: str) -> str:
    try:
        res = subprocess.run(
            ["git", "-C", str(repo), *args],
            capture_output=True,
            text=True,
            timeout=2.5,
        )
        if res.returncode == 0:
            return res.stdout.strip()
    except Exception:
        pass
    return ""


def _deep_merge(target: dict[str, Any], patch: dict[str, Any]) -> dict[str, Any]:
    for k, v in patch.items():
        if isinstance(v, dict) and isinstance(target.get(k), dict):
            _deep_merge(target[k], v)
        else:
            target[k] = copy.deepcopy(v)
    return target


def update_state_file(data_dir: Path | None, workspace_path: str, patch: dict[str, Any]) -> dict[str, Any]:
    root = Path(workspace_path).expanduser().resolve()
    factory_dir = root / ".factory"
    factory_dir.mkdir(parents=True, exist_ok=True)
    state_file = factory_dir / "state.json"

    patch_copy = copy.deepcopy(patch)
    story_updates = patch_copy.pop("story_updates", None)
    tech_debt_notes = patch_copy.pop("tech_debt_notes", None)

    state = default_state(root.name)
    if state_file.is_file():
        try:
            loaded = json.loads(state_file.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                _deep_merge(state, loaded)
        except Exception:
            pass

    prev_phase = str(state.get("phase") or "").upper()
    _deep_merge(state, patch_copy)
    state["updated_at"] = now_iso()
    new_phase = str(state.get("phase") or "").upper()

    if tech_debt_notes is None:
        eval_patch = patch_copy.get("nodes", {}).get("evaluator", {}) if isinstance(patch_copy.get("nodes"), dict) else {}
        if (
            isinstance(eval_patch, dict)
            and isinstance(eval_patch.get("non_blocking_notes"), list)
            and str(state.get("phase") or "").upper() in {"MERGED", "DONE", "COMPLETED"}
        ):
            tech_debt_notes = eval_patch.get("non_blocking_notes")

    tmp = state_file.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")
    tmp.replace(state_file)

    has_story_updates = isinstance(story_updates, dict) and bool(story_updates)
    has_tech_debt = isinstance(tech_debt_notes, list) and any(
        isinstance(n, str) and n.strip() for n in tech_debt_notes
    )
    if has_story_updates or has_tech_debt:
        backlog_file = factory_dir / "backlog.json"
        backlog_data: dict[str, Any] = {"sprints": [], "stories": [], "updated_at": now_iso()}
        if backlog_file.is_file():
            try:
                loaded_backlog = json.loads(backlog_file.read_text(encoding="utf-8"))
                if isinstance(loaded_backlog, dict):
                    backlog_data = loaded_backlog
            except Exception:
                pass
        if not isinstance(backlog_data.get("sprints"), list):
            backlog_data["sprints"] = []
        if not isinstance(backlog_data.get("stories"), list):
            backlog_data["stories"] = []

        stories = backlog_data["stories"]
        changed_backlog = False

        if has_story_updates and isinstance(story_updates, dict):
            for item in stories:
                if isinstance(item, dict) and item.get("id") in story_updates:
                    upd = story_updates[item["id"]]
                    if isinstance(upd, dict):
                        _deep_merge(item, upd)
                        changed_backlog = True

        if has_tech_debt and isinstance(tech_debt_notes, list):
            existing_titles: set[str] = set()
            existing_td_nums: list[int] = []
            for st in stories:
                if not isinstance(st, dict):
                    continue
                t = str(st.get("title") or "").strip()
                if t:
                    existing_titles.add(t)
                m = re.match(r"^TD-(\d+)$", str(st.get("id") or ""))
                if m:
                    existing_td_nums.append(int(m.group(1)))
            next_idx = max(existing_td_nums, default=0) + 1
            for raw_note in tech_debt_notes:
                if not isinstance(raw_note, str):
                    continue
                note = raw_note.strip()
                if not note or note in existing_titles:
                    continue
                existing_titles.add(note)
                stories.append({
                    "id": f"TD-{next_idx:02d}",
                    "sprint_id": "BACKLOG",
                    "node": "",
                    "title": note,
                    "description": f"Auto-captured Evaluator non-blocking note from Sprint {state.get('sprint_id', '001')}.",
                    "status": "BACKLOG",
                    "tag": "Tech Debt",
                    "points": 1,
                    "acceptance_criteria": [note],
                })
                next_idx += 1
                changed_backlog = True

        if changed_backlog or not backlog_file.is_file():
            backlog_data["updated_at"] = now_iso()
            btmp = backlog_file.with_suffix(".json.tmp")
            btmp.write_text(json.dumps(backlog_data, indent=2) + "\n", encoding="utf-8")
            btmp.replace(backlog_file)

    if new_phase in _DONE_PHASES and prev_phase != new_phase:
        try:
            ledger_backlog: dict[str, Any] = {"sprints": [], "stories": []}
            backlog_file = factory_dir / "backlog.json"
            if backlog_file.is_file():
                try:
                    loaded_bl = json.loads(backlog_file.read_text(encoding="utf-8"))
                    if isinstance(loaded_bl, dict):
                        ledger_backlog = loaded_bl
                except Exception:
                    pass
            usage_for_ledger = build_usage(root, state, ledger_backlog)
            if usage_for_ledger.get("available"):
                write_token_ledger(root, usage_for_ledger)
        except Exception:
            pass

    register_workspace(data_dir, str(root))
    return state


def _derive_story_live_fields(
    story: dict[str, Any],
    state: dict[str, Any],
    merged_branches: set[str],
) -> dict[str, Any]:
    item = copy.deepcopy(story)
    saved_col = str(item.get("status") or "BACKLOG").upper()
    branch = str(item.get("branch") or "")
    sprint_id = str(item.get("sprint_id") or "")
    active_sprint = str(state.get("sprint_id") or "")
    phase = str(state.get("phase") or "IDLE").upper()
    nodes = state.get("nodes") if isinstance(state.get("nodes"), dict) else {}
    node_key = str(item.get("node") or "")
    node_obj = nodes.get(node_key) if isinstance(nodes.get(node_key), dict) else {}
    node_status = str(node_obj.get("status") or "IDLE").upper()

    verifier_st = str((nodes.get("verifier") or {}).get("status") or "IDLE").upper()
    tester_st = str((nodes.get("tester") or {}).get("status") or "IDLE").upper()
    evaluator_st = str((nodes.get("evaluator") or {}).get("status") or "IDLE").upper()
    merge_st = str((nodes.get("merge_gate") or {}).get("status") or "IDLE").upper()
    trunk_st = str((nodes.get("trunk_check") or {}).get("status") or "IDLE").upper()
    retry_count = int(state.get("retry_count") or 0)

    item["model"] = str(node_obj.get("model") or item.get("model") or "")
    if node_obj.get("branch"):
        item["branch"] = str(node_obj["branch"])
        branch = item["branch"]
    item["files_changed"] = node_obj.get("files_changed") or item.get("files_changed") or []
    item["rework"] = False
    item["live_active"] = False

    if saved_col == "DONE" or (branch and branch != "main" and branch in merged_branches):
        item["column"] = "DONE"
        return item

    if sprint_id != active_sprint:
        item["column"] = saved_col if saved_col in {
            "BACKLOG", "SPRINT_READY", "IN_PROGRESS", "QA_GATES", "REVIEW", "MERGE_GATE", "DONE"
        } else "BACKLOG"
        return item

    # Active sprint automatic real-time state derivation
    if phase in {"MERGED", "DONE", "COMPLETED"} or trunk_st == "PASS" or (
        phase not in {"POST_MERGE_REGRESSION", "TRUNK_CHECK"} and merge_st == "PASS" and trunk_st != "LIVE"
    ):
        item["column"] = "DONE"
    elif phase in {"POST_MERGE_REGRESSION", "TRUNK_CHECK"} or trunk_st == "LIVE":
        item["column"] = "MERGE_GATE"
        item["live_active"] = trunk_st == "LIVE"
    elif phase in {"READY_FOR_MERGE", "READY_FOR_HUMAN_MERGE"} or merge_st == "READY":
        item["column"] = "MERGE_GATE"
    elif evaluator_st == "FAIL" or verifier_st == "FAIL" or tester_st == "FAIL" or node_status == "FAIL":
        item["column"] = "IN_PROGRESS"
        item["rework"] = True
        item["retry_count"] = max(1, retry_count)
    elif phase == "EVALUATION" or evaluator_st in {"LIVE", "PASS"}:
        item["column"] = "REVIEW"
        item["live_active"] = evaluator_st == "LIVE"
    elif (
        phase == "VERIFY_AND_TEST"
        or verifier_st in {"LIVE", "PASS"}
        or tester_st in {"LIVE", "PASS"}
    ):
        item["column"] = "QA_GATES"
        item["live_active"] = verifier_st == "LIVE" or tester_st == "LIVE"
    elif node_status == "PASS":
        item["column"] = "QA_GATES"
    elif node_status == "LIVE" or (node_key == "foundation" and phase == "FOUNDATION"):
        item["column"] = "IN_PROGRESS"
        item["live_active"] = True
        if retry_count > 0:
            item["rework"] = True
            item["retry_count"] = retry_count
    else:
        item["column"] = "SPRINT_READY"

    return item


def _safe_int(val: Any) -> int:
    try:
        return max(0, int(val or 0))
    except (TypeError, ValueError):
        return 0


def _cache_hit_pct(fresh_input: int, cache_read: int) -> float:
    denom = fresh_input + cache_read
    if denom <= 0:
        return 0.0
    return round(100.0 * cache_read / denom, 1)


def _metrics_dict(fresh_input: int, cache_read: int, output: int, turns: int) -> dict[str, Any]:
    fi = _safe_int(fresh_input)
    cr = _safe_int(cache_read)
    out = _safe_int(output)
    return {
        "fresh_input": fi,
        "cache_read": cr,
        "output": out,
        "fresh_burn": fi + out,
        "total_context": fi + cr + out,
        "turns": _safe_int(turns),
        "cache_hit_pct": _cache_hit_pct(fi, cr),
    }


def _display_model(model_raw: str) -> str:
    raw = (model_raw or "").strip()
    if not raw or raw.lower() == "unknown":
        return "Unknown"
    if " " in raw and not re.search(r"[-_]", raw):
        return raw
    low = raw.lower()
    if low in _MODEL_DISPLAY_MAP:
        return _MODEL_DISPLAY_MAP[low]
    if low.startswith("gemini-4-") and not re.match(r"^gemini-4-\d+-", low):
        low = low[len("gemini-4-"):]
    tokens = [t for t in re.split(r"[-_]+", low) if t]
    if not tokens:
        return "Unknown"
    tier = ""
    if len(tokens) > 1 and tokens[-1] in _TIER_SUFFIX_MAP:
        tier = _TIER_SUFFIX_MAP[tokens.pop()]
    formatted: list[str] = []
    digit_run: list[str] = []
    for tok in tokens:
        if tok.isdigit():
            digit_run.append(tok)
        else:
            if digit_run:
                formatted.append(".".join(digit_run))
                digit_run = []
            formatted.append(tok.title() if tok.isalpha() else tok)
    if digit_run:
        formatted.append(".".join(digit_run))
    name = " ".join(formatted)
    return f"{name} ({tier})" if tier else name


def _unquote_arg(val: Any) -> str:
    if val is None:
        return ""
    if isinstance(val, str):
        s = val.strip()
        if len(s) >= 2 and s[0] == '"' and s[-1] == '"':
            try:
                parsed = json.loads(s)
                if isinstance(parsed, str):
                    return parsed.strip()
            except Exception:
                return s[1:-1].strip()
        return s
    return str(val).strip()


def _uri_to_path(uri_or_path: str) -> str:
    s = (uri_or_path or "").strip()
    if s.startswith("file://"):
        try:
            return unquote(urlparse(s).path)
        except Exception:
            return s
    return s


def _parse_iso_ts(ts: str) -> datetime | None:
    s = (ts or "").strip()
    if not s:
        return None
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except ValueError:
        return None


def _node_to_activity(node: str) -> str:
    n = (node or "").strip().lower()
    if n in {"foundation", "worker_1", "worker_2", "worker_3", "rework", "staging_merge"}:
        return "Dev"
    if n in {"tester", "trunk_check"}:
        return "Test"
    if n == "verifier":
        return "Verify"
    if n == "evaluator":
        return "Review"
    if n in {"orchestrator", "merge_gate"}:
        return "Orchestration"
    return "Dev"


def _infer_child_node(
    type_name: str,
    role: str,
    branch: str = "",
    registry_node: str = "",
    parent_node: str = "orchestrator",
) -> str:
    m_branch = re.search(r"-w([1-3])(?:-|$)", branch or "")
    if m_branch:
        return f"worker_{m_branch.group(1)}"

    tn = (type_name or "").strip().lower()
    rl = (role or "").strip().lower()

    if tn == "factory-verifier":
        return "verifier"
    if tn == "factory-evaluator":
        return "evaluator"
    if tn == "factory-tester":
        if any(k in rl for k in ("trunk", "post-merge", "post merge", "stage 8")):
            return "trunk_check"
        return "tester"

    if any(k in rl for k in ("foundation", "phase 0", "stage 2")):
        return "foundation"
    if re.search(r"\b(?:worker[ _-]?1|w1|3a|slice[ _-]?1)\b", rl):
        return "worker_1"
    if re.search(r"\b(?:worker[ _-]?2|w2|3b|slice[ _-]?2)\b", rl):
        return "worker_2"
    if re.search(r"\b(?:worker[ _-]?3|w3|3c|slice[ _-]?3)\b", rl):
        return "worker_3"
    if any(k in rl for k in ("verifier", "5a")):
        return "verifier"
    if any(k in rl for k in ("trunk", "post-merge", "post merge", "stage 8")):
        return "trunk_check"
    if any(k in rl for k in ("tester", "5b", "holdout")):
        return "tester"
    if any(k in rl for k in ("rework", "polish", "staging")):
        return "staging_merge"
    if any(k in rl for k in ("evaluator", "stage 6")):
        return "evaluator"

    rn = (registry_node or "").strip().lower()
    if rn in _DAG_NODE_LABELS and rn != "orchestrator":
        return rn
    if parent_node in _DAG_NODE_LABELS and parent_node != "orchestrator":
        return parent_node
    return "worker_1"


def _classify_failure_reason(text: str) -> str:
    up = (text or "").upper()
    if any(tok in up for tok in ("RESOURCE_EXHAUSTED", "429", "QUOTA", "RATE_LIMIT", "RATE LIMIT")):
        return "429 quota"
    if "TIMEOUT" in up or "TIMED OUT" in up:
        return "timeout"
    return "error"


def _step_has_error_marker(step: dict[str, Any]) -> bool:
    status = str(step.get("status") or "").strip().upper()
    step_type = str(step.get("type") or "").strip().upper()
    if status in {"ERROR", "FAILED", "RESOURCE_EXHAUSTED"}:
        return True
    if step_type in {"ERROR", "FAILED", "FAILURE"}:
        return True
    if step.get("error"):
        return True
    content = str(step.get("content") or "")
    if step_type != "PLANNER_RESPONSE":
        if "RESOURCE_EXHAUSTED" in content or "encountered an error" in content:
            return True
    elif status and status != "DONE" and "RESOURCE_EXHAUSTED" in content:
        return True
    return False


def _extract_child_ref_from_step(step: dict[str, Any]) -> tuple[str, str]:
    cid = str(step.get("conversationId") or "").strip()
    log_uri = str(step.get("logAbsoluteUri") or "").strip()
    if not cid or not log_uri:
        content = str(step.get("content") or "")
        if not cid:
            m_cid = _CONV_ID_RE.search(content)
            if m_cid:
                cid = m_cid.group(1).strip()
        if not log_uri:
            m_uri = _LOG_URI_RE.search(content)
            if m_uri:
                log_uri = m_uri.group(1).strip()
    return cid, _uri_to_path(log_uri) if log_uri else ""


def _sibling_transcript_path(parent_path: Path, child_id: str) -> str:
    if not child_id:
        return ""
    try:
        # Match <brain>/<parent_cid>/.system_generated/logs/transcript.jsonl
        logs_dir = parent_path.parent
        sys_gen_dir = logs_dir.parent
        parent_cid_dir = sys_gen_dir.parent
        brain_dir = parent_cid_dir.parent
        if logs_dir.name == "logs" and sys_gen_dir.name == ".system_generated":
            cand = brain_dir / child_id / ".system_generated" / "logs" / "transcript.jsonl"
            if cand.is_file():
                return str(cand.resolve())
    except Exception:
        pass
    return ""


def _empty_parsed_transcript(path_str: str) -> dict[str, Any]:
    return {
        "path": path_str,
        "turns": [],
        "turn_count": 0,
        "fresh_input": 0,
        "cache_read": 0,
        "output": 0,
        "fresh_burn": 0,
        "total_context": 0,
        "cache_hit_pct": 0.0,
        "model_raw": "",
        "started_at": "",
        "ended_at": "",
        "duration_s": 0,
        "mtime": 0.0,
        "last_step_is_error": False,
        "error_reason": "",
        "has_final_response": False,
        "spawn_calls": [],
        "resumed_ids": [],
        "failed_ids": [],
        "failed_reasons": {},
        "has_invoke_subagent": False,
    }


def parse_transcript(path: str | Path) -> dict[str, Any]:
    """Parse an Antigravity transcript.jsonl file, cached by (path, mtime_ns, size)."""
    if not path:
        return _empty_parsed_transcript("")
    try:
        resolved = Path(_uri_to_path(str(path))).expanduser().resolve()
        st = resolved.stat()
    except OSError:
        return _empty_parsed_transcript(str(path))
    if not resolved.is_file():
        return _empty_parsed_transcript(str(resolved))

    cache_key = (str(resolved), st.st_mtime_ns, st.st_size)
    cached = _TRANSCRIPT_CACHE.get(cache_key)
    if cached is not None:
        return cached

    steps: list[dict[str, Any]] = []
    try:
        raw_text = resolved.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return _empty_parsed_transcript(str(resolved))

    for line in raw_text.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except (json.JSONDecodeError, ValueError):
            continue
        if isinstance(obj, dict):
            steps.append(obj)

    turns: list[dict[str, Any]] = []
    model_counts: Counter[str] = Counter()
    sum_in = 0
    sum_cache = 0
    sum_out = 0
    prev_total_in: int | None = None
    first_ts = ""
    last_ts = ""
    spawn_calls: list[dict[str, str]] = []
    resumed_ids: set[str] = set()
    failed_ids: set[str] = set()
    failed_reasons: dict[str, str] = {}
    has_invoke_subagent = False

    n_steps = len(steps)
    for idx, step in enumerate(steps):
        ts = str(step.get("created_at") or "").strip()
        if ts:
            if not first_ts or ts < first_ts:
                first_ts = ts
            if not last_ts or ts > last_ts:
                last_ts = ts

        step_type = str(step.get("type") or "").strip().upper()
        if step_type == "SYSTEM_MESSAGE":
            content = str(step.get("content") or "")
            m_sender = _SYS_SENDER_RE.search(content)
            sender_val = m_sender.group(1).strip().lower() if m_sender else ""
            # Only attribute errors from system notices, never from child summary prose
            if not sender_val or sender_val == "system":
                sys_reason = _classify_failure_reason(content)
                for m_err in _SYS_ERR_ID_RE.finditer(content):
                    fcid = m_err.group(1).strip()
                    failed_ids.add(fcid)
                    if fcid not in failed_reasons or failed_reasons[fcid] == "error":
                        failed_reasons[fcid] = sys_reason
                if "RESOURCE_EXHAUSTED" in content or "encountered an error" in content:
                    for m_cid in _CONV_ID_RE.finditer(content):
                        fcid = m_cid.group(1).strip()
                        failed_ids.add(fcid)
                        if fcid not in failed_reasons or failed_reasons[fcid] == "error":
                            failed_reasons[fcid] = sys_reason
            continue

        if step_type != "PLANNER_RESPONSE":
            continue

        fi = _safe_int(step.get("input_tokens"))
        cr = _safe_int(step.get("cache_read_tokens"))
        out = _safe_int(step.get("output_tokens"))
        cur_total_in = fi + cr
        delta_in = fi if prev_total_in is None else (cur_total_in - prev_total_in)
        prev_total_in = cur_total_in

        model_raw = str(step.get("model") or "").strip()
        if model_raw:
            model_counts[model_raw] += 1

        raw_tcs = step.get("tool_calls")
        tool_calls = raw_tcs if isinstance(raw_tcs, list) else []
        tool_names: list[str] = []
        invoke_entries: list[tuple[int, dict[str, Any]]] = []

        for tc_idx, tc in enumerate(tool_calls):
            if not isinstance(tc, dict):
                continue
            t_name = str(tc.get("name") or "").strip()
            if not t_name:
                continue
            tool_names.append(t_name)
            tc_args = tc.get("args") if isinstance(tc.get("args"), dict) else {}
            if t_name == "invoke_subagent":
                has_invoke_subagent = True
                invoke_entries.append((tc_idx, tc_args))
            elif t_name == "send_message":
                recipient = _unquote_arg(tc_args.get("Recipient") or tc_args.get("recipient"))
                if recipient:
                    resumed_ids.add(recipient)

        if invoke_entries:
            resp_steps: list[dict[str, Any]] = []
            j = idx + 1
            while j < n_steps:
                nxt = steps[j]
                nxt_type = str(nxt.get("type") or "").strip().upper()
                if nxt_type == "PLANNER_RESPONSE":
                    break
                if nxt_type not in {"USER_INPUT", "SYSTEM_MESSAGE"}:
                    resp_steps.append(nxt)
                j += 1

            refs_by_resp = [_extract_child_ref_from_step(rs) for rs in resp_steps]
            non_empty_refs = [r for r in refs_by_resp if r[0]]
            for tc_idx, tc_args in invoke_entries:
                cid = ""
                cpath = ""
                if tc_idx < len(refs_by_resp) and refs_by_resp[tc_idx][0]:
                    cid, cpath = refs_by_resp[tc_idx]
                elif len(invoke_entries) == 1 and len(non_empty_refs) == 1:
                    cid, cpath = non_empty_refs[0]
                if cid and not cpath:
                    cpath = _sibling_transcript_path(resolved, cid)
                spawn_calls.append({
                    "conversation_id": cid,
                    "transcript_path": cpath,
                    "role": _unquote_arg(tc_args.get("Role") or tc_args.get("role")),
                    "type_name": _unquote_arg(tc_args.get("TypeName") or tc_args.get("type_name")),
                    "model_arg": _unquote_arg(tc_args.get("Model") or tc_args.get("model")),
                })

        sum_in += fi
        sum_cache += cr
        sum_out += out
        turns.append({
            "turn": len(turns) + 1,
            "ts": ts,
            "fresh_input": fi,
            "cache_read": cr,
            "output": out,
            "delta_input": delta_in,
            "tools": tool_names,
            "model_raw": model_raw,
        })

    primary_model = model_counts.most_common(1)[0][0] if model_counts else ""
    dt_start = _parse_iso_ts(first_ts)
    dt_end = _parse_iso_ts(last_ts)
    duration_s = max(0, int((dt_end - dt_start).total_seconds())) if (dt_start and dt_end) else 0

    last_step_is_error = False
    error_reason = ""
    has_final_response = False
    if steps:
        last_step = steps[-1]
        last_step_is_error = _step_has_error_marker(last_step)
        if last_step_is_error:
            err_blob = " ".join(str(last_step.get(k) or "") for k in ("status", "error", "content"))
            error_reason = _classify_failure_reason(err_blob)
        last_type = str(last_step.get("type") or "").strip().upper()
        last_status = str(last_step.get("status") or "").strip().upper()
        last_tcs = last_step.get("tool_calls") if isinstance(last_step.get("tool_calls"), list) else []
        if last_type == "PLANNER_RESPONSE" and not last_tcs and last_status in {"", "DONE"} and not last_step_is_error:
            has_final_response = True

    result = {
        "path": str(resolved),
        "turns": turns,
        "turn_count": len(turns),
        "fresh_input": sum_in,
        "cache_read": sum_cache,
        "output": sum_out,
        "fresh_burn": sum_in + sum_out,
        "total_context": sum_in + sum_cache + sum_out,
        "cache_hit_pct": _cache_hit_pct(sum_in, sum_cache),
        "model_raw": primary_model,
        "started_at": first_ts,
        "ended_at": last_ts,
        "duration_s": duration_s,
        "mtime": st.st_mtime,
        "last_step_is_error": last_step_is_error,
        "error_reason": error_reason,
        "has_final_response": has_final_response,
        "spawn_calls": spawn_calls,
        "resumed_ids": sorted(resumed_ids),
        "failed_ids": sorted(failed_ids),
        "failed_reasons": failed_reasons,
        "has_invoke_subagent": has_invoke_subagent,
    }
    if len(_TRANSCRIPT_CACHE) >= MAX_TRANSCRIPT_CACHE_ENTRIES:
        _TRANSCRIPT_CACHE.clear()
    _TRANSCRIPT_CACHE[cache_key] = result
    return result


def resolve_children(
    parent_transcript: str | Path,
    *,
    _visited_paths: set[str] | None = None,
    _visited_ids: set[str] | None = None,
    _registry: dict[str, dict[str, Any]] | None = None,
    _parent_id: str = "",
    _parent_node: str = "orchestrator",
    _depth: int = 1,
    _max_depth: int = 8,
) -> list[dict[str, Any]]:
    """Recursively discover child subagent transcripts from invoke_subagent calls (cycle-safe)."""
    if _depth > _max_depth or not parent_transcript:
        return []
    try:
        resolved_parent = str(Path(_uri_to_path(str(parent_transcript))).expanduser().resolve())
    except OSError:
        resolved_parent = str(parent_transcript)

    visited_paths = _visited_paths if _visited_paths is not None else set()
    visited_ids = _visited_ids if _visited_ids is not None else set()
    if resolved_parent in visited_paths:
        return []
    visited_paths.add(resolved_parent)

    parent_id = _parent_id
    if not parent_id:
        m_pid = _BRAIN_CONVERSATION_ID_RE.search(resolved_parent)
        if m_pid:
            parent_id = m_pid.group(1)
    if parent_id:
        visited_ids.add(parent_id)

    parsed = parse_transcript(resolved_parent)
    resumed_set = set(parsed.get("resumed_ids") or [])
    failed_set = set(parsed.get("failed_ids") or [])
    failed_reasons_map = parsed.get("failed_reasons") if isinstance(parsed.get("failed_reasons"), dict) else {}
    registry = _registry or {}

    children: list[dict[str, Any]] = []
    for call in parsed.get("spawn_calls") or []:
        cid = str(call.get("conversation_id") or "").strip()
        if not cid or cid in visited_ids:
            continue
        reg_entry = registry.get(cid) if isinstance(registry.get(cid), dict) else {}
        cpath = str(call.get("transcript_path") or reg_entry.get("transcript_path") or "").strip()
        if cpath:
            try:
                cpath_resolved = str(Path(_uri_to_path(cpath)).expanduser().resolve())
            except OSError:
                cpath_resolved = cpath
        else:
            cpath_resolved = ""

        if cpath_resolved and cpath_resolved in visited_paths:
            continue
        visited_ids.add(cid)

        role = str(call.get("role") or "").strip()
        type_name = str(call.get("type_name") or "").strip()
        node = _infer_child_node(
            type_name=type_name,
            role=role,
            branch=str(reg_entry.get("branch") or ""),
            registry_node=str(reg_entry.get("node") or ""),
            parent_node=_parent_node,
        )
        children.append({
            "session_id": cid,
            "parent_id": parent_id,
            "role": role,
            "type_name": type_name,
            "model_arg": str(call.get("model_arg") or "").strip(),
            "transcript_path": cpath_resolved,
            "node": node,
            "depth": _depth,
            "resumed": cid in resumed_set,
            "failed_in_parent": cid in failed_set,
            "failed_reason_in_parent": str(failed_reasons_map.get(cid) or ""),
        })
        if cpath_resolved and Path(cpath_resolved).is_file():
            children.extend(
                resolve_children(
                    cpath_resolved,
                    _visited_paths=visited_paths,
                    _visited_ids=visited_ids,
                    _registry=registry,
                    _parent_id=cid,
                    _parent_node=node,
                    _depth=_depth + 1,
                    _max_depth=_max_depth,
                )
            )
    return children


def _read_token_ledger(root: Path) -> list[dict[str, Any]]:
    ledger_file = root / ".factory" / "token_ledger.json"
    if not ledger_file.is_file():
        return []
    try:
        raw = json.loads(ledger_file.read_text(encoding="utf-8"))
    except Exception:
        return []
    entries = raw.get("sprints") if isinstance(raw, dict) else (raw if isinstance(raw, list) else [])
    if not isinstance(entries, list):
        return []
    clean: list[dict[str, Any]] = []
    for item in entries:
        if not isinstance(item, dict):
            continue
        sid = str(item.get("sprint_id") or "").strip()
        if not sid:
            continue
        clean.append({
            "sprint_id": sid,
            "title": str(item.get("title") or f"Sprint {sid}"),
            "dev": _safe_int(item.get("dev")),
            "test": _safe_int(item.get("test")),
            "verify": _safe_int(item.get("verify")),
            "review": _safe_int(item.get("review")),
            "orchestration": _safe_int(item.get("orchestration")),
            "fresh_burn": _safe_int(item.get("fresh_burn")),
            "total_context": _safe_int(item.get("total_context")),
            "story_points": _safe_int(item.get("story_points")),
            "tokens_per_point": _safe_int(item.get("tokens_per_point")),
            "rework_tokens": _safe_int(item.get("rework_tokens")),
            "failed_tokens": _safe_int(item.get("failed_tokens")),
        })
    return clean


def write_token_ledger(root: Path, usage: dict[str, Any]) -> None:
    """Persist sanitized sprint-level token counts (zero paths) to .factory/token_ledger.json."""
    if not root or not isinstance(usage, dict) or not usage.get("available"):
        return
    factory_dir = root / ".factory"
    if not factory_dir.is_dir():
        return

    sprint_id = str(usage.get("sprint_id") or "").strip()
    if not sprint_id:
        return
    totals = usage.get("totals") if isinstance(usage.get("totals"), dict) else {}
    by_activity = usage.get("by_activity") if isinstance(usage.get("by_activity"), list) else []
    act_map = {str(a.get("activity") or ""): _safe_int(a.get("fresh_burn")) for a in by_activity if isinstance(a, dict)}

    title = f"Sprint {sprint_id}"
    for sp in usage.get("by_sprint") or []:
        if isinstance(sp, dict) and str(sp.get("sprint_id") or "") == sprint_id and sp.get("title"):
            title = str(sp["title"])
            break

    ledger_entry = {
        "sprint_id": sprint_id,
        "title": title,
        "dev": act_map.get("Dev", 0),
        "test": act_map.get("Test", 0),
        "verify": act_map.get("Verify", 0),
        "review": act_map.get("Review", 0),
        "orchestration": act_map.get("Orchestration", 0),
        "fresh_burn": _safe_int(totals.get("fresh_burn")),
        "total_context": _safe_int(totals.get("total_context")),
        "story_points": _safe_int(totals.get("story_points")),
        "tokens_per_point": _safe_int(totals.get("tokens_per_point")),
        "rework_tokens": _safe_int(totals.get("rework_tokens")),
        "failed_tokens": _safe_int(totals.get("failed_tokens")),
        "recorded_at": now_iso(),
    }

    ledger_file = factory_dir / "token_ledger.json"
    existing_entries: list[dict[str, Any]] = []
    if ledger_file.is_file():
        try:
            raw = json.loads(ledger_file.read_text(encoding="utf-8"))
            raw_list = raw.get("sprints") if isinstance(raw, dict) else (raw if isinstance(raw, list) else [])
            if isinstance(raw_list, list):
                existing_entries = [
                    it for it in raw_list if isinstance(it, dict) and str(it.get("sprint_id") or "") != sprint_id
                ]
        except Exception:
            existing_entries = []

    sanitized_existing: list[dict[str, Any]] = []
    for it in existing_entries:
        sid = str(it.get("sprint_id") or "").strip()
        if not sid:
            continue
        sanitized_existing.append({
            "sprint_id": sid,
            "title": str(it.get("title") or f"Sprint {sid}"),
            "dev": _safe_int(it.get("dev")),
            "test": _safe_int(it.get("test")),
            "verify": _safe_int(it.get("verify")),
            "review": _safe_int(it.get("review")),
            "orchestration": _safe_int(it.get("orchestration")),
            "fresh_burn": _safe_int(it.get("fresh_burn")),
            "total_context": _safe_int(it.get("total_context")),
            "story_points": _safe_int(it.get("story_points")),
            "tokens_per_point": _safe_int(it.get("tokens_per_point")),
            "rework_tokens": _safe_int(it.get("rework_tokens")),
            "failed_tokens": _safe_int(it.get("failed_tokens")),
            "recorded_at": str(it.get("recorded_at") or ""),
        })

    sanitized_existing.append(ledger_entry)
    sanitized_existing.sort(key=lambda r: r["sprint_id"])
    payload = {"sprints": sanitized_existing}
    tmp = factory_dir / f"token_ledger.json.{os.getpid()}.tmp"
    try:
        tmp.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
        tmp.replace(ledger_file)
    except OSError:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass


def _allocate_integer_pro_rata(pool: int, weights: list[int]) -> list[int]:
    if not weights:
        return []
    total_w = sum(weights)
    if total_w <= 0:
        eff_weights = [1] * len(weights)
        total_w = len(weights)
    else:
        eff_weights = weights
    shares = [(pool * w) // total_w for w in eff_weights]
    rem = pool - sum(shares)
    if rem:
        largest_idx = max(range(len(eff_weights)), key=lambda i: (eff_weights[i], -i))
        shares[largest_idx] += rem
    return shares


def build_usage(
    root: Path | None,
    state: dict[str, Any] | None = None,
    backlog: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Aggregate exact token usage from Antigravity transcript.jsonl files referenced by usage_sessions.json."""
    if not root or not root.is_dir():
        return {"available": False}
    reg_file = root / ".factory" / "usage_sessions.json"
    if not reg_file.is_file():
        return {"available": False}
    try:
        raw_reg = json.loads(reg_file.read_text(encoding="utf-8"))
    except Exception:
        return {"available": False}
    if not isinstance(raw_reg, dict) or not raw_reg:
        return {"available": False}

    registry: dict[str, dict[str, Any]] = {
        str(k).strip(): v for k, v in raw_reg.items() if str(k).strip() and isinstance(v, dict)
    }
    if not registry:
        return {"available": False}

    state_dict = state if isinstance(state, dict) else {}
    backlog_dict = backlog if isinstance(backlog, dict) else {}
    active_sprint = str(state_dict.get("sprint_id") or "001").strip() or "001"

    # Filter registry candidates for the active sprint (or untagged sessions)
    reg_candidates: dict[str, dict[str, Any]] = {}
    for cid, entry in registry.items():
        ent_sprint = str(entry.get("sprint_id") or "").strip()
        if ent_sprint in {"", active_sprint}:
            reg_candidates[cid] = entry
    if not reg_candidates:
        return {"available": False}

    # Parse available registry transcripts
    reg_parsed: dict[str, dict[str, Any]] = {}
    known_child_ids: set[str] = set()
    for cid, entry in reg_candidates.items():
        tpath = str(entry.get("transcript_path") or "").strip()
        if not tpath:
            continue
        p_path = Path(_uri_to_path(tpath)).expanduser()
        if not p_path.is_file():
            continue
        parsed = parse_transcript(p_path)
        reg_parsed[cid] = parsed
        for call in parsed.get("spawn_calls") or []:
            child_cid = str(call.get("conversation_id") or "").strip()
            if child_cid:
                known_child_ids.add(child_cid)

    if not reg_parsed:
        return {"available": False}

    # Identify Orchestrator: root session with invoke_subagent calls (most spawns, tie-break earliest first_seen),
    # else earliest-seen root session.
    def _sort_key_orch(cid: str) -> tuple[int, int, int, str, str]:
        p = reg_parsed[cid]
        ent = reg_candidates[cid]
        is_root = 0 if cid not in known_child_ids else 1
        has_spawns = 0 if p.get("has_invoke_subagent") else 1
        neg_spawns = -len(p.get("spawn_calls") or [])
        first_seen = str(ent.get("first_seen") or p.get("started_at") or "9999")
        return (is_root, has_spawns, neg_spawns, first_seen, cid)

    orch_id = sorted(reg_parsed.keys(), key=_sort_key_orch)[0]

    # Discover all descendants recursively from Orchestrator first, then any other root sessions in registry
    child_meta_by_id: dict[str, dict[str, Any]] = {}
    root_order = [orch_id] + [cid for cid in sorted(reg_parsed.keys()) if cid != orch_id and cid not in known_child_ids]
    for r_cid in root_order:
        r_parsed = reg_parsed[r_cid]
        descendants = resolve_children(
            r_parsed["path"],
            _registry=registry,
            _parent_id=r_cid,
            _parent_node="orchestrator" if r_cid == orch_id else str(reg_candidates[r_cid].get("node") or "worker_1"),
        )
        for ch in descendants:
            ch_id = ch["session_id"]
            if ch_id == orch_id or ch_id in child_meta_by_id:
                continue
            child_meta_by_id[ch_id] = ch

    # Assemble unique session list (Orchestrator + discovered descendants + any unlinked registry sessions)
    session_ids_ordered: list[str] = [orch_id]
    for ch_id in child_meta_by_id:
        if ch_id not in session_ids_ordered:
            session_ids_ordered.append(ch_id)
    for r_cid in sorted(reg_parsed.keys()):
        if r_cid not in session_ids_ordered:
            session_ids_ordered.append(r_cid)

    now_epoch = time.time()
    agent_records: list[dict[str, Any]] = []
    turns_by_session: dict[str, list[dict[str, Any]]] = {}
    timeline_events: list[tuple[str, str, int, int, int, str]] = []

    for sid in session_ids_ordered:
        is_orch = sid == orch_id
        reg_ent = registry.get(sid) if isinstance(registry.get(sid), dict) else {}
        ch_meta = child_meta_by_id.get(sid)

        if sid in reg_parsed:
            parsed = reg_parsed[sid]
        elif ch_meta and ch_meta.get("transcript_path") and Path(ch_meta["transcript_path"]).is_file():
            parsed = parse_transcript(ch_meta["transcript_path"])
        elif ch_meta and ch_meta.get("failed_in_parent"):
            parsed = _empty_parsed_transcript("")
        else:
            continue

        reg_phase = str(reg_ent.get("phase") or "").strip().upper()
        reg_retry = _safe_int(reg_ent.get("retry_count"))
        if reg_retry > 0:
            attempt = reg_retry + 1
        elif reg_phase == "REWORK":
            attempt = 2
        else:
            attempt = 1

        if is_orch:
            node = "orchestrator"
            role = "Orchestrator"
            type_name = "orchestrator"
        elif ch_meta:
            node = ch_meta["node"]
            type_name = ch_meta["type_name"] or "subagent"
            role = ch_meta["role"] or _DAG_NODE_LABELS.get(node, node)
        else:
            node = str(reg_ent.get("node") or "worker_1").strip().lower()
            if node not in _DAG_NODE_LABELS:
                node = "worker_1"
            type_name = "worker"
            role = _DAG_NODE_LABELS.get(node, node)

        activity = _node_to_activity(node)

        model_raw = (
            str(parsed.get("model_raw") or "").strip()
            or str(reg_ent.get("model") or "").strip()
            or (str(ch_meta.get("model_arg") or "").strip() if ch_meta else "")
            or "unknown"
        )
        model_display = _display_model(model_raw)

        failed_flag = bool(parsed.get("last_step_is_error")) or bool(ch_meta and ch_meta.get("failed_in_parent"))
        resumed_flag = (not is_orch) and bool(ch_meta and ch_meta.get("resumed"))
        mtime = float(parsed.get("mtime") or 0.0)
        if failed_flag:
            status = "FAILED"
        elif resumed_flag:
            status = "RESUMED"
        elif mtime > 0.0 and (now_epoch - mtime) <= RUNNING_RECENCY_SECONDS and not parsed.get("has_final_response"):
            status = "RUNNING"
        else:
            status = "DONE"

        turns = parsed.get("turns") or []
        session_turn_rows: list[dict[str, Any]] = []
        turn_phase = reg_phase or _NODE_DEFAULT_PHASE.get(node, "WORKERS")
        for t in turns:
            t_tools = list(t.get("tools") or [])
            t_in = _safe_int(t.get("fresh_input"))
            t_cache = _safe_int(t.get("cache_read"))
            t_out = _safe_int(t.get("output"))
            t_num = _safe_int(t.get("turn"))
            t_ts = str(t.get("ts") or "")
            session_turn_rows.append({
                "turn": t_num,
                "ts": t_ts,
                "fresh_input": t_in,
                "cache_read": t_cache,
                "output": t_out,
                "delta_input": int(t.get("delta_input") or 0),
                "tools": t_tools,
            })
            timeline_events.append((t_ts, sid, t_num, t_in + t_out, t_in + t_cache + t_out, turn_phase))

        turns_by_session[sid] = session_turn_rows
        fi = _safe_int(parsed.get("fresh_input"))
        cr = _safe_int(parsed.get("cache_read"))
        out = _safe_int(parsed.get("output"))
        t_count = _safe_int(parsed.get("turn_count"))
        is_failed = status == "FAILED"
        is_rework = attempt > 1 or reg_phase == "REWORK"
        if is_failed:
            cand_reasons = [
                str(parsed.get("error_reason") or "").strip(),
                str(ch_meta.get("failed_reason_in_parent") or "").strip() if ch_meta else "",
            ]
            failure_reason = next((r for r in cand_reasons if r and r != "error"), "") or next(
                (r for r in cand_reasons if r), "error"
            )
        else:
            failure_reason = ""
        rec = {
            "session_id": sid,
            "role": role,
            "type_name": type_name,
            "model": model_display,
            "model_raw": model_raw,
            "node": node,
            "activity": activity,
            "attempt": attempt,
            "status": status,
            "is_rework": bool(is_rework),
            "failure_reason": failure_reason,
            "started_at": str(parsed.get("started_at") or reg_ent.get("first_seen") or ""),
            "ended_at": str(parsed.get("ended_at") or reg_ent.get("last_seen") or ""),
            "duration_s": _safe_int(parsed.get("duration_s")),
            "is_orchestrator": is_orch,
            "_is_failed": is_failed,
            **_metrics_dict(fi, cr, out, t_count),
        }
        agent_records.append(rec)

    if not agent_records:
        return {"available": False}

    # Totals
    tot_in = sum(r["fresh_input"] for r in agent_records)
    tot_cache = sum(r["cache_read"] for r in agent_records)
    tot_out = sum(r["output"] for r in agent_records)
    tot_turns = sum(r["turns"] for r in agent_records)
    tot_metrics = _metrics_dict(tot_in, tot_cache, tot_out, tot_turns)
    failed_tokens = sum(r["fresh_burn"] for r in agent_records if r["_is_failed"])
    rework_tokens = sum(r["fresh_burn"] for r in agent_records if r["is_rework"] and not r["_is_failed"])
    rework_and_failed_tokens = failed_tokens + rework_tokens
    rework_pct = round(100.0 * rework_and_failed_tokens / tot_metrics["fresh_burn"], 1) if tot_metrics["fresh_burn"] > 0 else 0.0

    # by_agent (sorted by fresh_burn desc, stripping internal keys)
    by_agent = [
        {k: v for k, v in r.items() if not k.startswith("_")}
        for r in sorted(agent_records, key=lambda r: (-r["fresh_burn"], -r["total_context"], r["session_id"]))
    ]

    # Helper to accumulate metrics groups
    def _acc(bucket: dict[Any, list[int]], key: Any, r: dict[str, Any]) -> None:
        arr = bucket.setdefault(key, [0, 0, 0, 0])
        arr[0] += r["fresh_input"]
        arr[1] += r["cache_read"]
        arr[2] += r["output"]
        arr[3] += r["turns"]

    # by_stage (ordered by DAG order, only nodes with any usage)
    stage_acc: dict[str, list[int]] = {}
    stage_rework: dict[str, int] = {}
    stage_failed: dict[str, int] = {}
    for r in agent_records:
        nid = r["node"]
        _acc(stage_acc, nid, r)
        if r["_is_failed"]:
            stage_failed[nid] = stage_failed.get(nid, 0) + r["fresh_burn"]
        elif r["is_rework"]:
            stage_rework[nid] = stage_rework.get(nid, 0) + r["fresh_burn"]
    by_stage: list[dict[str, Any]] = []
    ordered_nodes = sorted(stage_acc.keys(), key=lambda n: (_DAG_NODE_INDEX.get(n, 999), n))
    for nid in ordered_nodes:
        fi, cr, out, tc = stage_acc[nid]
        if fi == 0 and cr == 0 and out == 0 and tc == 0:
            continue
        by_stage.append({
            "node": nid,
            "label": _DAG_NODE_LABELS.get(nid, nid),
            "stage": _DAG_NODE_STAGES.get(nid, "Stage 3"),
            "activity": _node_to_activity(nid),
            **_metrics_dict(fi, cr, out, tc),
            "rework_tokens": stage_rework.get(nid, 0),
            "failed_tokens": stage_failed.get(nid, 0),
        })

    # by_model
    model_acc: dict[str, list[int]] = {}
    model_raw_counts: dict[str, Counter[str]] = {}
    for r in agent_records:
        md = r["model"]
        _acc(model_acc, md, r)
        model_raw_counts.setdefault(md, Counter())[r["model_raw"]] += max(1, r["turns"])
    by_model: list[dict[str, Any]] = []
    for md, (fi, cr, out, tc) in model_acc.items():
        m_raw = model_raw_counts[md].most_common(1)[0][0]
        by_model.append({
            "model": md,
            "model_raw": m_raw,
            **_metrics_dict(fi, cr, out, tc),
        })
    by_model.sort(key=lambda r: (-r["fresh_burn"], -r["total_context"], r["model"]))

    # by_activity
    act_acc: dict[str, list[int]] = {}
    for r in agent_records:
        _acc(act_acc, r["activity"], r)
    by_activity: list[dict[str, Any]] = []
    for act in _ACTIVITY_ORDER:
        fi, cr, out, tc = act_acc.get(act, [0, 0, 0, 0])
        by_activity.append({"activity": act, **_metrics_dict(fi, cr, out, tc)})

    # by_story with exact integer pro-rata shared allocation
    raw_stories = backlog_dict.get("stories") if isinstance(backlog_dict.get("stories"), list) else []
    sprint_stories = [
        st for st in raw_stories if isinstance(st, dict) and str(st.get("sprint_id") or "").strip() == active_sprint
    ]
    by_story: list[dict[str, Any]] = []
    if sprint_stories:
        direct_by_idx = [0] * len(sprint_stories)
        node_to_indices: dict[str, list[int]] = {}
        story_points_list: list[int] = []
        for idx, st in enumerate(sprint_stories):
            pts = _safe_int(st.get("points"))
            story_points_list.append(pts)
            st_node = str(st.get("node") or "").strip().lower()
            if st_node:
                node_to_indices.setdefault(st_node, []).append(idx)

        shared_pool = 0
        for nid, (fi, _cr, out, _tc) in stage_acc.items():
            node_fresh = fi + out
            if node_fresh <= 0:
                continue
            matched = node_to_indices.get(nid) or []
            if nid in _SHARED_STORY_NODES or not matched:
                shared_pool += node_fresh
            elif len(matched) == 1:
                direct_by_idx[matched[0]] += node_fresh
            else:
                local_weights = [story_points_list[i] for i in matched]
                local_shares = _allocate_integer_pro_rata(node_fresh, local_weights)
                for i, sh in zip(matched, local_shares):
                    direct_by_idx[i] += sh

        alloc_by_idx = _allocate_integer_pro_rata(shared_pool, story_points_list)
        for idx, st in enumerate(sprint_stories):
            d = direct_by_idx[idx]
            a = alloc_by_idx[idx]
            total_st = d + a
            pts = story_points_list[idx]
            by_story.append({
                "story_id": str(st.get("id") or ""),
                "title": str(st.get("title") or ""),
                "sprint_id": active_sprint,
                "points": pts,
                "node": str(st.get("node") or ""),
                "direct": d,
                "allocated": a,
                "total": total_st,
                "tokens_per_point": int(round(total_st / pts)) if pts > 0 else 0,
                "status": str(st.get("column") or st.get("status") or "BACKLOG"),
            })

    story_points_total = sum(s["points"] for s in by_story)
    tokens_per_point_total = (
        int(round(tot_metrics["fresh_burn"] / story_points_total)) if story_points_total > 0 else 0
    )

    totals = {
        **tot_metrics,
        "failed_tokens": failed_tokens,
        "rework_tokens": rework_tokens,
        "rework_and_failed_tokens": rework_and_failed_tokens,
        "rework_pct": rework_pct,
        "story_points": story_points_total,
        "tokens_per_point": tokens_per_point_total,
    }

    # by_sprint (ledger history + live sprint)
    sprint_title = f"Sprint {active_sprint}"
    raw_sprints = backlog_dict.get("sprints") if isinstance(backlog_dict.get("sprints"), list) else []
    for sp in raw_sprints:
        if isinstance(sp, dict) and str(sp.get("id") or "").strip() == active_sprint and sp.get("title"):
            sprint_title = str(sp["title"])
            break
    else:
        ft = str(state_dict.get("feature_title") or "").strip()
        if ft and not ft.startswith("Idle"):
            sprint_title = ft

    act_fresh = {a["activity"]: a["fresh_burn"] for a in by_activity}
    live_sprint_row = {
        "sprint_id": active_sprint,
        "title": sprint_title,
        "dev": act_fresh.get("Dev", 0),
        "test": act_fresh.get("Test", 0),
        "verify": act_fresh.get("Verify", 0),
        "review": act_fresh.get("Review", 0),
        "orchestration": act_fresh.get("Orchestration", 0),
        "fresh_burn": totals["fresh_burn"],
        "total_context": totals["total_context"],
        "story_points": story_points_total,
        "tokens_per_point": tokens_per_point_total,
        "rework_tokens": rework_tokens,
        "failed_tokens": failed_tokens,
    }
    sprint_map = {row["sprint_id"]: row for row in _read_token_ledger(root)}
    sprint_map[active_sprint] = live_sprint_row
    by_sprint = [sprint_map[k] for k in sorted(sprint_map.keys())]

    # timeline (cumulative, time-ordered)
    timeline_events.sort(key=lambda item: (item[0] or "9999", item[1], item[2]))
    cum_fresh = 0
    cum_total = 0
    timeline: list[dict[str, Any]] = []
    for t_ts, _sid, _tnum, t_fresh, t_total, t_phase in timeline_events:
        cum_fresh += t_fresh
        cum_total += t_total
        timeline.append({
            "ts": t_ts,
            "cumulative_fresh": cum_fresh,
            "cumulative_total": cum_total,
            "phase": t_phase,
        })

    return {
        "available": True,
        "sprint_id": active_sprint,
        "totals": totals,
        "by_stage": by_stage,
        "by_agent": by_agent,
        "by_model": by_model,
        "by_activity": by_activity,
        "by_story": by_story,
        "by_sprint": by_sprint,
        "timeline": timeline,
        "turns_by_session": turns_by_session,
    }


def build_snapshot(
    data_dir: Path | None,
    workspace_path: str | None = None,
    selected_branch: str | None = None,
    event_limit: int = 80,
) -> dict[str, Any]:
    workspaces = discover_workspaces(data_dir, workspace_path)
    chosen_path = workspace_path or (workspaces[0]["path"] if workspaces else "")
    root = Path(chosen_path).expanduser().resolve() if chosen_path else None

    state = default_state(root.name if root else "No Workspace Connected")
    recent_events: list[dict[str, Any]] = []
    git_branches: list[str] = []
    merged_branches: set[str] = set()
    backlog: dict[str, Any] = {"sprints": [], "stories": [], "updated_at": ""}
    branch_diff: dict[str, Any] = {
        "branch": "",
        "base": state.get("base_branch", "main"),
        "log_oneline": "",
        "diff_stat": "",
        "unified_diff": "",
        "files": [],
    }

    if root and root.is_dir():
        state_file = root / ".factory" / "state.json"
        if state_file.is_file():
            try:
                loaded = json.loads(state_file.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    _deep_merge(state, loaded)
            except Exception:
                pass
        normalize_state(state)

        events_file = root / ".factory" / "events.jsonl"
        if events_file.is_file():
            try:
                lines = events_file.read_text(encoding="utf-8", errors="replace").splitlines()
                for line in lines[-max(1, min(event_limit, 250)):]:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        recent_events.append(json.loads(line))
                    except json.JSONDecodeError:
                        pass
            except OSError:
                pass

        if (root / ".git").exists():
            raw_branches = _run_git(root, "branch", "--list", "factory/*", "--format=%(refname:short)")
            git_branches = [b.strip() for b in raw_branches.splitlines() if b.strip()]
            base_branch = str(state.get("base_branch") or "main")
            if _run_git(root, "rev-parse", "--verify", base_branch):
                raw_merged = _run_git(root, "branch", "--merged", base_branch, "--list", "factory/*", "--format=%(refname:short)")
                for mb in raw_merged.splitlines():
                    mb_clean = mb.strip()
                    if mb_clean:
                        # Only count as merged if branch has at least 1 commit and is not equal to empty base
                        merged_branches.add(mb_clean)
            target_branch = selected_branch or str(state.get("staging_branch") or "")
            if target_branch and _run_git(root, "rev-parse", "--verify", target_branch):
                branch_diff["branch"] = target_branch
                branch_diff["base"] = base_branch
                if _run_git(root, "rev-parse", "--verify", base_branch):
                    branch_diff["log_oneline"] = _run_git(root, "log", "--oneline", "-n", "15", f"{base_branch}..{target_branch}")
                    branch_diff["diff_stat"] = _run_git(root, "diff", "--stat", f"{base_branch}...{target_branch}")
                    files_raw = _run_git(root, "diff", "--name-only", f"{base_branch}...{target_branch}")
                    branch_diff["files"] = [f for f in files_raw.splitlines() if f.strip()]
                    udiff = _run_git(root, "diff", f"{base_branch}...{target_branch}")
                    if len(udiff) > MAX_DIFF_CHARS:
                        udiff = udiff[:MAX_DIFF_CHARS] + "\n\n... [diff truncated at 16 KB]"
                    branch_diff["unified_diff"] = udiff

        backlog_file = root / ".factory" / "backlog.json"
        if backlog_file.is_file():
            try:
                raw_backlog = json.loads(backlog_file.read_text(encoding="utf-8"))
                if isinstance(raw_backlog, dict):
                    sprints = raw_backlog.get("sprints") if isinstance(raw_backlog.get("sprints"), list) else []
                    raw_stories = raw_backlog.get("stories") if isinstance(raw_backlog.get("stories"), list) else []
                    # Exclude branches pointing at base HEAD with 0 commits ahead from auto-DONE
                    base_sha = _run_git(root, "rev-parse", str(state.get("base_branch") or "main")) if (root / ".git").exists() else ""
                    truly_merged = set()
                    for mb in merged_branches:
                        mb_sha = _run_git(root, "rev-parse", mb)
                        if mb_sha and mb_sha != base_sha:
                            truly_merged.add(mb)
                    stories = [
                        _derive_story_live_fields(st, state, truly_merged)
                        for st in raw_stories
                        if isinstance(st, dict)
                    ]
                    backlog = {
                        "sprints": sprints,
                        "stories": stories,
                        "updated_at": str(raw_backlog.get("updated_at") or ""),
                    }
            except Exception:
                pass

    try:
        usage = build_usage(root, state, backlog)
        if not isinstance(usage, dict) or "available" not in usage:
            usage = {"available": False}
    except Exception:
        usage = {"available": False}

    return {
        "workspace": str(root) if root else "",
        "workspaces": workspaces,
        "state": state,
        "backlog": backlog,
        "recent_events": recent_events,
        "git_branches": git_branches,
        "branch_diff": branch_diff,
        "usage": usage,
    }
