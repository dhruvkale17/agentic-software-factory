"""Deterministic Gear 2 Software Factory pipeline for Antigravity `run_workflow`.

Args schema:
  {
    "sprint_id": "001",
    "feature_title": "Short feature title",
    "goal": "Feature goal, acceptance criteria, and constraints",
    "worker_tier": "pro"  # optional: "pro" | "flash" (default: "pro")
  }
"""

from __future__ import annotations

import json
import re
import subprocess
from datetime import datetime, timezone
from pathlib import Path


MAX_RETRIES = 2
REPO = Path(WORKSPACES[0]).resolve()
FACTORY_DIR = REPO / ".factory"
STATE_PATH = FACTORY_DIR / "state.json"
SPECS_DIR = FACTORY_DIR / "specs"


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _git(*cmd: str, cwd: Path = REPO, check: bool = True) -> subprocess.CompletedProcess[str]:
    res = subprocess.run(
        ["git", "-C", str(cwd), *cmd],
        capture_output=True,
        text=True,
    )
    if check and res.returncode != 0:
        raise RuntimeError(f"git {' '.join(cmd)} failed: {res.stderr.strip() or res.stdout.strip()}")
    return res


def _load_state(sprint_id: str, feature_title: str) -> dict:
    if STATE_PATH.is_file():
        try:
            data = json.loads(STATE_PATH.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
        except Exception:
            pass
    return {
        "project": REPO.name,
        "sprint_id": sprint_id,
        "feature_title": feature_title,
        "gear": "FACTORY",
        "phase": "IDLE",
        "retry_count": 0,
        "max_retries": MAX_RETRIES,
        "staging_branch": f"factory/{sprint_id}-staging",
        "base_branch": "main",
        "updated_at": _now_iso(),
        "nodes": {
            "orchestrator": {"status": "IDLE", "model": "Inherit", "branch": "main", "summary": "", "owned_paths": [], "files_changed": []},
            "foundation": {"status": "IDLE", "model": "Worker Tier", "branch": f"factory/{sprint_id}-staging", "summary": "", "owned_paths": [], "files_changed": []},
            "worker_1": {"status": "IDLE", "model": "Worker Tier", "title": "Worker 1", "branch": "", "summary": "", "owned_paths": [], "files_changed": [], "diff_stat": ""},
            "worker_2": {"status": "IDLE", "model": "Worker Tier", "title": "Worker 2", "branch": "", "summary": "", "owned_paths": [], "files_changed": [], "diff_stat": ""},
            "worker_3": {"status": "IDLE", "model": "Worker Tier", "title": "Worker 3", "branch": "", "summary": "", "owned_paths": [], "files_changed": [], "diff_stat": ""},
            "verifier": {"status": "IDLE", "model": "Flash", "branch": f"factory/{sprint_id}-staging", "summary": "", "checks": []},
            "tester": {"status": "IDLE", "model": "Worker Tier", "branch": f"factory/{sprint_id}-staging", "summary": "", "unit_passed": 0, "unit_total": 0, "holdout_passed": 0, "holdout_total": 0, "checks": []},
            "evaluator": {"status": "IDLE", "model": "Inherit", "branch": f"factory/{sprint_id}-staging", "summary": "", "stage1_spec": None, "stage2_quality": None, "checks": []},
            "merge_gate": {"status": "IDLE", "model": "Human Gate", "branch": f"factory/{sprint_id}-staging", "summary": "Option A: Human Merge Gate"},
        },
    }


def _save_state(state: dict) -> None:
    FACTORY_DIR.mkdir(parents=True, exist_ok=True)
    state["updated_at"] = _now_iso()
    tmp = STATE_PATH.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")
    tmp.replace(STATE_PATH)


def _slugify(value: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")
    return slug[:24] or "slice"


sprint_id = str(args.get("sprint_id") or "001")
feature_title = str(args.get("feature_title") or "Factory Sprint")
goal = str(args.get("goal") or feature_title)
worker_tier = str(args.get("worker_tier") or "pro")
if worker_tier not in {"pro", "flash", "flash_lite", "inherit"}:
    worker_tier = "pro"

base_branch = "main"
staging_branch = f"factory/{sprint_id}-staging"

SPECS_DIR.mkdir(parents=True, exist_ok=True)
state = _load_state(sprint_id, feature_title)
state["sprint_id"] = sprint_id
state["feature_title"] = feature_title
state["gear"] = "FACTORY"
state["phase"] = "PLANNING"
state["retry_count"] = 0
state["max_retries"] = MAX_RETRIES
state["staging_branch"] = staging_branch
state["base_branch"] = base_branch
state["nodes"]["orchestrator"].update({
    "status": "LIVE",
    "branch": base_branch,
    "summary": f"Planning sprint {sprint_id}: {feature_title}",
})
_save_state(state)

# ---------------------------------------------------------------------------
# Phase 1: Spec & Slice Plan
# ---------------------------------------------------------------------------
phase("1. Spec & Slice Plan")
plan_schema = {
    "type": "object",
    "properties": {
        "spec_markdown": {"type": "string"},
        "foundation_needed": {"type": "boolean"},
        "foundation_owned_paths": {"type": "array", "items": {"type": "string"}},
        "foundation_task": {"type": "string"},
        "worker_slices": {
            "type": "array",
            "maxItems": 3,
            "items": {
                "type": "object",
                "properties": {
                    "slug": {"type": "string"},
                    "title": {"type": "string"},
                    "owned_paths": {"type": "array", "items": {"type": "string"}},
                    "read_only_paths": {"type": "array", "items": {"type": "string"}},
                    "prompt": {"type": "string"},
                },
                "required": ["slug", "title", "owned_paths", "prompt"],
            },
        },
    },
    "required": ["spec_markdown", "foundation_needed", "worker_slices"],
}

plan = await agent(
    f"""Create the atomic Software Factory Sprint Spec for sprint `{sprint_id}` in `{REPO}`.
Feature: {feature_title}
Goal: {goal}

Instructions:
1. Read `AGENTS.md` (if present) and inspect the existing repo layout without reading `.factory/holdouts/`.
2. Partition the work into:
   - Optional Phase 0 Foundation (`foundation_needed: true/false`) for shared hotspot files (manifests, dependencies, DB schemas, shared public interfaces).
   - At most 3 parallel worker slices (`worker_slices`, max 3) with STRICTLY DISJOINT `owned_paths`.
3. Return `spec_markdown` containing Goal, Acceptance Criteria, Shared Hotspots, and Disjoint Write-Sets, plus the structured slice plan.""",
    schema=plan_schema,
    role="Sprint Planner",
    type_name="self",
    workspace="inherit",
    model="inherit",
)

spec_file = SPECS_DIR / f"{sprint_id}-{_slugify(feature_title)}.md"
spec_file.write_text(plan["spec_markdown"].strip() + "\n", encoding="utf-8")

slices = plan.get("worker_slices", [])[:3]
for idx in range(1, 4):
    key = f"worker_{idx}"
    if idx <= len(slices):
        sl = slices[idx - 1]
        slug = _slugify(sl["slug"])
        branch_name = f"factory/{sprint_id}-w{idx}-{slug}"
        sl["branch"] = branch_name
        state["nodes"][key].update({
            "status": "PENDING",
            "title": sl["title"],
            "branch": branch_name,
            "owned_paths": sl["owned_paths"],
            "files_changed": [],
            "diff_stat": "",
            "summary": sl["prompt"][:160],
        })
    else:
        state["nodes"][key].update({
            "status": "IDLE",
            "title": f"Worker {idx}",
            "branch": "",
            "owned_paths": [],
            "files_changed": [],
            "diff_stat": "",
            "summary": "Unused slice",
        })

state["nodes"]["orchestrator"]["status"] = "PASS"
state["nodes"]["orchestrator"]["summary"] = f"Spec written to {spec_file.name}"
_save_state(state)

# ---------------------------------------------------------------------------
# Phase 2: Phase 0 Foundation
# ---------------------------------------------------------------------------
phase("2. Phase 0 Foundation")
_git("checkout", "-B", staging_branch, base_branch)

if plan.get("foundation_needed"):
    state["phase"] = "FOUNDATION"
    state["nodes"]["foundation"].update({
        "status": "LIVE",
        "branch": staging_branch,
        "owned_paths": plan.get("foundation_owned_paths", []),
        "summary": (plan.get("foundation_task") or "Updating shared hotspots")[:160],
    })
    _save_state(state)

    foundation_res = await agent(
        f"""You are Phase 0 Foundation Worker on branch `{staging_branch}` in `{REPO}`.
Owned writable paths: {json.dumps(plan.get("foundation_owned_paths", []))}
Spec file: `{spec_file}`

Task:
{plan.get("foundation_task", "Implement shared hotspot/interface prerequisites.")}

Rules:
- Work directly on branch `{staging_branch}`.
- Modify ONLY your owned writable paths. Never read `.factory/holdouts/`.
- Commit your Phase 0 foundation changes to `{staging_branch}` before finishing.""",
        schema={
            "type": "object",
            "properties": {
                "commit_hash": {"type": "string"},
                "files_changed": {"type": "array", "items": {"type": "string"}},
                "summary": {"type": "string"},
            },
            "required": ["commit_hash", "files_changed", "summary"],
        },
        role="Phase 0 Foundation",
        type_name="factory-worker",
        workspace="inherit",
        model=worker_tier,
    )
    state["nodes"]["foundation"].update({
        "status": "PASS",
        "files_changed": foundation_res.get("files_changed", []),
        "summary": foundation_res.get("summary", "Foundation committed"),
    })
else:
    state["nodes"]["foundation"].update({
        "status": "PASS",
        "summary": "No shared hotspot changes required",
    })
_save_state(state)

# ---------------------------------------------------------------------------
# Phase 3: Parallel Branch Workers (Max 3)
# ---------------------------------------------------------------------------
phase("3. Parallel Branch Workers")
state["phase"] = "WORKERS"
for idx in range(1, len(slices) + 1):
    state["nodes"][f"worker_{idx}"]["status"] = "LIVE"
_save_state(state)

worker_schema = {
    "type": "object",
    "properties": {
        "branch": {"type": "string"},
        "commit_hash": {"type": "string"},
        "files_changed": {"type": "array", "items": {"type": "string"}},
        "test_command_run": {"type": "string"},
        "summary": {"type": "string"},
    },
    "required": ["branch", "commit_hash", "files_changed", "summary"],
}

async def _run_slice(idx: int, sl: dict) -> dict:
    branch_name = sl["branch"]
    return await agent(
        f"""You are Software Factory Worker #{idx} (`FACTORY_ROLE=worker`, `FACTORY_NODE=worker_{idx}`).
Main repository path: `{REPO}`
Base staging branch: `{staging_branch}`
Your assigned branch: `{branch_name}`
Spec file: `{spec_file}`

Owned writable paths (STRICT — touch NOTHING outside these):
{json.dumps(sl["owned_paths"], indent=2)}

Read-only reference paths:
{json.dumps(sl.get("read_only_paths", []), indent=2)}

Task:
{sl["prompt"]}

Mandatory Git Persistence Steps:
1. Ensure `{branch_name}` is branched from `{staging_branch}` (`git checkout -B {branch_name} {staging_branch}` — if `{staging_branch}` isn't local in this shared workspace, `git fetch "{REPO}" {staging_branch}:{staging_branch}` first).
2. Implement + write targeted tests within `owned_paths`. Never read `.factory/holdouts/`.
3. Commit cleanly on `{branch_name}`.
4. Persist your branch into the main repo before exiting: if `$(pwd)` != `{REPO}`, run `git push "{REPO}" HEAD:refs/heads/{branch_name} --force-with-lease` (or `git -C "{REPO}" fetch "$(pwd)" {branch_name}:{branch_name}`) and verify `git -C "{REPO}" rev-parse --verify {branch_name}` succeeds.""",
        schema=worker_schema,
        role=f"Worker {idx}: {sl['title']}",
        type_name="factory-worker",
        workspace="share",
        model=worker_tier,
    )

worker_results = await parallel(
    list(enumerate(slices, start=1)),
    lambda pair: _run_slice(pair[0], pair[1]),
)

for idx, res in enumerate(worker_results, start=1):
    branch_name = slices[idx - 1]["branch"]
    diff_stat = _git("diff", "--stat", f"{staging_branch}...{branch_name}", check=False).stdout.strip()
    state["nodes"][f"worker_{idx}"].update({
        "status": "PASS",
        "branch": branch_name,
        "files_changed": res.get("files_changed", []),
        "diff_stat": diff_stat,
        "summary": res.get("summary", "Completed"),
    })
_save_state(state)

# ---------------------------------------------------------------------------
# Phase 4: Sequential Staging Integration
# ---------------------------------------------------------------------------
phase("4. Staging Integration")
state["phase"] = "INTEGRATION"
_save_state(state)

_git("checkout", staging_branch)
for sl in slices:
    branch_name = sl["branch"]
    _git("merge", "--no-ff", "-m", f"merge: {branch_name} into {staging_branch}", branch_name)
log(f"Merged {len(slices)} worker branch(es) sequentially into {staging_branch}.")

# ---------------------------------------------------------------------------
# Phase 5: Deterministic Gates & Two-Stage Evaluator (Max 2 Retries)
# ---------------------------------------------------------------------------
phase("5. Deterministic Gates & Two-Stage Evaluator")
approved = False

for attempt in range(1, MAX_RETRIES + 2):
    state["phase"] = "VERIFY_AND_TEST"
    state["retry_count"] = attempt - 1
    state["nodes"]["verifier"].update({"status": "LIVE", "summary": f"Attempt {attempt} running"})
    state["nodes"]["tester"].update({"status": "LIVE", "summary": f"Attempt {attempt} running"})
    state["nodes"]["evaluator"].update({"status": "IDLE", "summary": "Waiting for Verifier & Tester"})
    _save_state(state)

    verifier_schema = {
        "type": "object",
        "properties": {
            "passed": {"type": "boolean"},
            "write_set_ok": {"type": "boolean"},
            "checks": {"type": "array", "items": {"type": "string"}},
            "failures": {"type": "array", "items": {"type": "string"}},
            "summary": {"type": "string"},
        },
        "required": ["passed", "write_set_ok", "summary"],
    }
    tester_schema = {
        "type": "object",
        "properties": {
            "passed": {"type": "boolean"},
            "unit_passed": {"type": "integer"},
            "unit_total": {"type": "integer"},
            "holdout_passed": {"type": "integer"},
            "holdout_total": {"type": "integer"},
            "generalized_failures": {"type": "array", "items": {"type": "string"}},
            "summary": {"type": "string"},
        },
        "required": ["passed", "unit_passed", "unit_total", "holdout_passed", "holdout_total", "summary"],
    }

    verifier_res, tester_res = await parallel(
        ["verifier", "tester"],
        lambda kind: agent(
            f"""Verify branch `{staging_branch}` against spec `{spec_file}` and `AGENTS.md` in `{REPO}`.
Audit every worker branch write-set (`git diff --name-only {staging_branch}~{len(slices)}..{staging_branch}` and individual `factory/{sprint_id}-w*` branches), run build/lint commands, and check all domain guardrails.""",
            schema=verifier_schema,
            role="Factory Verifier",
            type_name="factory-verifier",
            workspace="inherit",
            model="flash",
        )
        if kind == "verifier"
        else agent(
            f"""Test branch `{staging_branch}` against `AGENTS.md` test commands and all blind scenarios in `.factory/holdouts/` in `{REPO}`.
Remember: NEVER leak raw holdout payloads into failure feedback; report generalized failure categories only.""",
            schema=tester_schema,
            role="Factory Tester",
            type_name="factory-tester",
            workspace="inherit",
            model=worker_tier,
        ),
    )

    state["nodes"]["verifier"].update({
        "status": "PASS" if verifier_res["passed"] else "FAIL",
        "checks": verifier_res.get("checks", []),
        "summary": verifier_res.get("summary", ""),
    })
    state["nodes"]["tester"].update({
        "status": "PASS" if tester_res["passed"] else "FAIL",
        "unit_passed": tester_res.get("unit_passed", 0),
        "unit_total": tester_res.get("unit_total", 0),
        "holdout_passed": tester_res.get("holdout_passed", 0),
        "holdout_total": tester_res.get("holdout_total", 0),
        "checks": tester_res.get("generalized_failures", []),
        "summary": tester_res.get("summary", ""),
    })
    _save_state(state)

    rework_notes: list[str] = []
    if not verifier_res["passed"]:
        rework_notes.append(f"Verifier failures: {verifier_res.get('failures') or verifier_res.get('summary')}")
    if not tester_res["passed"]:
        rework_notes.append(f"Tester failures: {tester_res.get('generalized_failures') or tester_res.get('summary')}")

    if not rework_notes:
        state["phase"] = "EVALUATION"
        state["nodes"]["evaluator"].update({"status": "LIVE", "summary": f"Two-Stage review (attempt {attempt})"})
        _save_state(state)

        eval_res = await agent(
            f"""Execute Two-Stage Review on `git diff {base_branch}...{staging_branch}` against `{spec_file}` and `AGENTS.md` in `{REPO}`.
Stage 1: Spec Compliance (must pass first). Stage 2: Code Quality & Architecture.""",
            schema={
                "type": "object",
                "properties": {
                    "approved": {"type": "boolean"},
                    "stage1_spec": {"type": "boolean"},
                    "stage2_quality": {"type": "boolean"},
                    "blocking_issues": {"type": "array", "items": {"type": "string"}},
                    "summary": {"type": "string"},
                },
                "required": ["approved", "stage1_spec", "stage2_quality", "blocking_issues", "summary"],
            },
            role="Factory Evaluator",
            type_name="factory-evaluator",
            workspace="inherit",
            model="inherit",
        )

        state["nodes"]["evaluator"].update({
            "status": "PASS" if eval_res["approved"] else "FAIL",
            "stage1_spec": eval_res["stage1_spec"],
            "stage2_quality": eval_res["stage2_quality"],
            "checks": eval_res.get("blocking_issues", []),
            "summary": eval_res.get("summary", ""),
        })
        _save_state(state)

        if eval_res["approved"]:
            approved = True
            break
        rework_notes.append(f"Evaluator blocking issues: {eval_res.get('blocking_issues') or eval_res.get('summary')}")

    if attempt <= MAX_RETRIES:
        log(f"Attempt {attempt} failed; starting targeted rework on {staging_branch}...")
        state["phase"] = "REWORK"
        _save_state(state)
        await agent(
            f"""Fix the following QA/Evaluator blocking issues directly on branch `{staging_branch}` in `{REPO}`.
Never read `.factory/holdouts/`. Commit your fix to `{staging_branch}`.

Issues:
{chr(10).join('- ' + n for n in rework_notes)}""",
            schema={"type": "string"},
            role=f"Rework Worker (Retry {attempt})",
            type_name="factory-worker",
            workspace="inherit",
            model=worker_tier,
        )
    else:
        state["phase"] = "ESCALATED_TO_HUMAN"
        state["nodes"]["merge_gate"].update({
            "status": "FAIL",
            "summary": f"Escalated after {MAX_RETRIES} retries",
        })
        _save_state(state)
        raise RuntimeError(f"Sprint {sprint_id} escalated after {MAX_RETRIES} retries: {'; '.join(rework_notes)}")

# ---------------------------------------------------------------------------
# Phase 6: Option A: Human Merge Gate
# ---------------------------------------------------------------------------
phase("6. Option A: Human Merge Gate")
_git("checkout", staging_branch)
diff_summary = _git("diff", "--stat", f"{base_branch}...{staging_branch}", check=False).stdout.strip()
branches_out = _git("branch", "--list", f"factory/{sprint_id}*", check=False).stdout.strip()

state["phase"] = "READY_FOR_MERGE"
state["nodes"]["merge_gate"].update({
    "status": "READY",
    "branch": staging_branch,
    "summary": f"Verified & approved on {staging_branch}. Awaiting human merge to {base_branch}.",
})
_save_state(state)

log(f"Sprint {sprint_id} READY_FOR_MERGE on {staging_branch} (main untouched).")
log(f"Branches:\n{branches_out}")
log(f"Diff summary ({base_branch}...{staging_branch}):\n{diff_summary}")
print(json.dumps({
    "status": "READY_FOR_MERGE",
    "staging_branch": staging_branch,
    "base_branch": base_branch,
    "branches": branches_out.splitlines(),
    "diff_stat": diff_summary,
    "merge_command": f"git checkout {base_branch} && git merge --no-ff {staging_branch}",
}, indent=2))
