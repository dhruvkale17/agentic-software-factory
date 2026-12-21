---
name: factory-sprint
description: >-
  Plan and execute a Gear 2 multi-agent Software Factory sprint: Spec Contract,
  Phase 0 hotspot lock, up to 3 parallel branch-isolated workers, sequential
  staging merge, parallel read-only Verifier + blind-holdout Tester, Two-Stage
  Evaluator (MAX_RETRIES = 2), and Option A Human Merge Gate.
---

# Factory Sprint (Gear 2 Execution Skill)

Use this skill whenever a request routes to **Gear 2 (FACTORY)** (`[Gear: FACTORY — ...]`) or begins with `factory:` / `sprint:`.

## Two Execution Modes

### Mode A (Default): Orchestrator-Driven Parallel `invoke_subagent` (Exact Model Pinning)
Use Mode A whenever you want Antigravity's exact named model routing (`Gemini Hydrogen (High)` for Workers/Tester, `Gemini Hydrogen (Medium)` for Verifier, `Gemini Carbon (Medium)` for Evaluator):

1. **Phase 1 — Atomic Spec Contract & State Init:**
   - Create `.factory/specs/<sprint_id>-<slug>.md` defining:
     - Goal & Acceptance Criteria
     - Shared Hotspots (Phase 0 files)
     - Up to **3** Disjoint Worker Slices (`w1`, `w2`, `w3`), each with an exact branch name (`factory/<sprint>-w<N>-<slug>`), `owned_writable_paths`, and `read_only_paths`.
   - Call `update_factory_state` (or write `.factory/state.json`) to set `phase: "PLANNING"`, `sprint_id`, `feature_title`, and slice summaries.

2. **Phase 0 — Foundation Hotspot Lock (Single-Threaded):**
   - Create branch `factory/<sprint>-staging` from `main` (never commit directly to `main`).
   - If shared hotspots (manifests, dependencies, DB schemas, shared interfaces) need edits first, invoke **1** `factory-worker` (`Model: "Gemini Hydrogen (High)"`, `Workspace: "inherit"`) to edit only those hotspots and commit on `factory/<sprint>-staging`.
   - Update `.factory/state.json` (`foundation: "PASS"`).

3. **Phase 3 — Parallel Branch-Isolated Workers (Hard Cap: Max 3):**
   - Fan out 1–3 `factory-worker` subagents in parallel via `invoke_subagent` (`Model: "Gemini Hydrogen (High)"`, `Workspace: "share"`).
   - Every worker prompt MUST include:
     - Exact branch name `factory/<sprint>-w<N>-<slug>` branched from `factory/<sprint>-staging`
     - Strict `owned_writable_paths` list and forbidden `.factory/holdouts/` notice
     - Instruction to commit to its branch AND verify/push its commit ref back to the main repo (`git -C <main_repo> fetch <worker_repo> factory/<sprint>-w<N>-<slug>:factory/<sprint>-w<N>-<slug>` if in a separate working copy) before finishing, because `Workspace: "share"` workspaces are ephemeral on exit.
   - Update `.factory/state.json` with each worker's branch, `files_changed`, `diff_stat`, and `PASS`/`FAIL` status.

4. **Phase 4 — Sequential Staging Merge:**
   - On `factory/<sprint>-staging` in the main workspace, merge each worker branch sequentially with `git merge --no-ff factory/<sprint>-w<N>-<slug>` so branch topology stays visible in `git log --graph`.
   - Keep `main` completely untouched.

5. **Phase 5 — Parallel QA Gates & Two-Stage Evaluator (`MAX_RETRIES = 2`):**
   - Loop `attempt` from `1` to `3` (initial run + up to 2 rework retries):
     - Run `factory-verifier` (`Model: "Gemini Hydrogen (Medium)"`, `Workspace: "inherit"`) and `factory-tester` (`Model: "Gemini Hydrogen (High)"`, `Workspace: "inherit"`) in parallel on `factory/<sprint>-staging`.
     - If either fails, skip Evaluator and record failures in `.factory/state.json`.
     - If both pass, run `factory-evaluator` (`Model: "Gemini Carbon (Medium)"`, `Workspace: "inherit"`) to execute Stage 1 (Spec Compliance) -> Stage 2 (Code Quality).
     - Update `.factory/state.json` (`verifier`, `tester`, `evaluator`, `retry_count`).
     - If Evaluator returns `APPROVED`, break!
     - If `attempt <= 2`, run targeted rework with `factory-worker` on `factory/<sprint>-staging` using the Verifier/Tester/Evaluator feedback (never leaking raw `.factory/holdouts/` fixtures), then re-run gates.
     - If `attempt == 3` still fails, set `.factory/state.json` `phase: "ESCALATED"` / `status: "ESCALATED_TO_HUMAN"` and present a triage report to the user.

6. **Phase 6 — Option A: Human Merge Gate & Post-Merge Regression:**
   - Verify working tree is clean on `factory/<sprint>-staging`.
   - Update `.factory/state.json`: `phase: "READY_FOR_MERGE"`, `merge_gate.status: "READY"`. (If `.factory/backlog.json` is present, active sprint story cards move automatically via `factory_snapshot.py`; once the user approves merging `factory/<sprint>-staging` into `main`, pass `"story_updates": {"<STORY_ID>": {"status": "DONE"}}` to `update_factory_state` so completed stories lock into the `Done (main)` Kanban column.)
   - Present the branch topology (`factory/<sprint>-w*` + `factory/<sprint>-staging`), `git diff --stat main...factory/<sprint>-staging`, QA summary, and ask the user for approval before running `git merge --no-ff factory/<sprint>-staging` into `main`.
   - **Post-Merge Regression Verification:** Immediately after merging to `main` (before pushing or declaring the sprint shipped), run the repository's full regression check (unit tests + live UI/emulator regression suite if configured in `AGENTS.md`) on `main` to confirm zero merge regressions on the integrated trunk.

---

### Mode B: Deterministic Script Mode (`run_workflow`)
For unattended or script-driven orchestration using tier aliases (`pro` / `flash` / `inherit`), execute [factory_pipeline.py](./scripts/factory_pipeline.py) via `run_workflow`:

```json
{
  "ScriptPath": "/Users/dhruvkale/.gemini/config/plugins/software-factory/skills/factory-sprint/scripts/factory_pipeline.py",
  "Description": "Run Gear 2 Software Factory sprint pipeline",
  "Args": {
    "sprint_id": "001",
    "feature_title": "Feature title",
    "goal": "Detailed goal and constraints",
    "worker_tier": "pro"
  }
}
```
