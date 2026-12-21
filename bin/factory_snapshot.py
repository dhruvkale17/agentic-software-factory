"""Shared state, workspace discovery, and Git inspection helpers for Factory Monitor."""

from __future__ import annotations

import copy
import json
import os
import re
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


MAX_DIFF_CHARS = 16000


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

    _deep_merge(state, patch_copy)
    state["updated_at"] = now_iso()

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

    return {
        "workspace": str(root) if root else "",
        "workspaces": workspaces,
        "state": state,
        "backlog": backlog,
        "recent_events": recent_events,
        "git_branches": git_branches,
        "branch_diff": branch_diff,
    }
