---
name: factory-sprint
description: >-
  Plan and execute an 8-stage Gear 2 multi-agent Software Factory sprint: Spec &
  Slice Plan with Pre-Sprint Ambiguity Gate, Shared Foundation hotspot lock, up
  to 3 parallel branch-isolated workers, Staging Merge, parallel Build/Lint/Security
  + isolated Unit/Holdout/Visual UI Tests, Two-Stage Evaluator with Warm-Context
  Slice Rework (MAX_RETRIES = 2), Human Merge Gate, and Main Trunk Check & Retro.
---

# Factory Sprint (Gear 2 Execution Skill — 8-Stage Pipeline)

Use this skill **only** when the user has explicitly opted in via `/factory` (and the request routes to **Gear 2 (FACTORY)** or begins with `/factory` / `factory:` / `sprint:`).

## Two Execution Modes

### Mode A (Default): Orchestrator-Driven Parallel `invoke_subagent` (Exact Model Pinning)
Use Mode A whenever you want Antigravity's exact named model routing (`Gemini Hydrogen (High)` for Workers/Tester, `Gemini Hydrogen (Medium)` for Verifier, `Gemini Carbon (Medium)` for Evaluator):

1. **Stage 1 — Spec & Slice Plan (`orchestrator`):**
   - **Pre-Sprint Ambiguity Gate:** Whenever product/UX scope, edge-case behavior, or architectural trade-offs are underspecified, ask clarifying questions via `ask_question` or an interactive Plan Artifact (`RequestFeedback: true`) *before* locking the spec. Proceed directly when deterministic.
   - Create `.factory/specs/<sprint_id>-<slug>.md` defining:
     - Goal & Acceptance Criteria
     - Shared Hotspots (Stage 2 Foundation files)
     - Up to **3** Disjoint Worker Slices (`w1`, `w2`, `w3`), each with an exact branch name (`factory/<sprint>-w<N>-<slug>`), `owned_writable_paths`, and `read_only_paths`.
   - Call `update_factory_state` (or atomically update `.factory/state.json`) to set `phase: "PLANNING"`, `sprint_id`, `feature_title`, active slice metadata, and mark any unused worker slots (`worker_1..3`) with `"status": "SKIPPED"` (`"summary": "Not needed for this sprint"`).

2. **Stage 2 — Shared Foundation (`foundation`):**
   - Create branch `factory/<sprint>-staging` from `main` (never commit directly to `main`).
   - If shared hotspots (manifests, dependencies, DB schemas, shared DI interfaces) need edits first, invoke **1** `factory-worker` (`Model: "Gemini Hydrogen (High)"`, `Workspace: "inherit"`) to edit only those hotspots and commit on `factory/<sprint>-staging`.
   - Update `.factory/state.json` (`foundation: "PASS"`).

3. **Stage 3A–3C — Feature Slices 1..3 (`worker_1..3`, Hard Cap: Max 3):**
   - Fan out 1–3 `factory-worker` subagents in parallel via `invoke_subagent` (`Model: "Gemini Hydrogen (High)"`, `Workspace: "share"`).
   - If `Workspace: "share"` is unavailable (e.g., when the primary workspace root is not a Git repository or differs from `<target_repo>`), fall back to an isolated worktree per slice (`git -C "<target_repo>" worktree add "<tmp_dir>" -b factory/<sprint>-w<N>-<slug> factory/<sprint>-staging`) and remove it cleanly after fetching (`git -C "<target_repo>" worktree remove "<tmp_dir>"`).
   - Retain each worker's `conversationId` for Warm-Context Rework in Stage 6.
   - Every worker prompt MUST include:
     - Exact branch name `factory/<sprint>-w<N>-<slug>` branched from `factory/<sprint>-staging`
     - Strict `owned_writable_paths` list and forbidden `.factory/holdouts/` notice
     - Instruction to commit to its branch AND persist its commit ref back to `<main_repo>` via `git -C "<main_repo>" fetch "$(pwd)" factory/<sprint>-w<N>-<slug>:factory/<sprint>-w<N>-<slug>` (and verify `git -C "<main_repo>" rev-parse --verify factory/<sprint>-w<N>-<slug>`) before exiting, because `Workspace: "share"` workspaces are ephemeral on exit. **Never** use `git push --force` or `--force-with-lease`.
   - Update `.factory/state.json` with each worker's branch, `files_changed`, `diff_stat`, and `PASS`/`FAIL` status.

4. **Stage 4 — Staging Merge (`staging_merge`):**
   - Set `state.nodes.staging_merge` to `LIVE` (`phase: "INTEGRATION"`).
   - On `factory/<sprint>-staging` in `<main_repo>`, merge each worker branch sequentially with `git merge --no-ff factory/<sprint>-w<N>-<slug>` so branch topology stays visible in `git log --graph`. Keep `main` completely untouched.
   - Update `state.nodes.staging_merge` to `PASS` with a concise summary of merged branches.

5. **Stage 5A & 5B — Parallel Build, Lint & Security (`verifier`) + Unit, Holdout & UI Tests (`tester`) (`MAX_RETRIES = 2`):**
   - Loop `attempt` from `1` to `3` (initial run + up to 2 rework retries):
     - Run `factory-verifier` (`Model: "Gemini Hydrogen (Medium)"`, `Workspace: "inherit"`) in parallel with `factory-tester` (`Model: "Gemini Hydrogen (High)"`, `Workspace: "share"`).
     - Using `Workspace: "share"` for `factory-tester` prevents Gradle/Cargo/Next build-lock contention with `factory-verifier` and isolates ephemeral blind-holdout test harnesses. Instruct `factory-tester` to run `git fetch "<main_repo>" <staging_branch>:<staging_branch> && git checkout -B <staging_branch> FETCH_HEAD` first when `$(pwd)` differs from `<main_repo>`.
     - **Detached Worktree Fallback:** When `Workspace: "share"` is unavailable (e.g., when the primary workspace root is not a Git repository or differs from the target repo), fall back to an isolated detached worktree via `git -C "<target_repo>" worktree add --detach "<tmp_dir>" factory/<sprint>-staging` and remove it cleanly afterwards (`git -C "<target_repo>" worktree remove --force "<tmp_dir>"`).
     - `factory-tester` executes unit/integration tests, UI/instrumentation suites, blind `.factory/holdouts/` verification, **Multimodal Visual Screenshot QA** (`read_file` on any generated `.png`/`.jpg` screenshots), and `browser` subagent verification for live web UIs when applicable.
     - If either Verifier or Tester fails, skip Evaluator and record failures in `.factory/state.json`.

6. **Stage 6 — Spec & Code Review (`evaluator`) & Warm-Context Slice Rework:**
   - When both `verifier` and `tester` pass, run `factory-evaluator` (`Model: "Gemini Carbon (Medium)"`, `Workspace: "inherit"`) to execute Stage 1 (Spec Compliance short-circuit) -> Stage 2 (Code Quality + Multimodal Visual Review of UI screenshots), returning slice-attributed `blocking_issues` (`[w1]`/`[w2]`/`[w3]`/`[staging]`) and actionable `non_blocking_notes`.
   - Update `.factory/state.json` (`verifier`, `tester`, `evaluator`, `retry_count`).
   - If Evaluator returns `APPROVED`, break!
   - If `attempt <= 2`, execute **Warm-Context Slice Rework**:
     - When failures belong to a single slice (`[wN]`), send the sanitized Verifier/Tester/Evaluator feedback (never leaking raw `.factory/holdouts/` fixtures) via `send_message` to that slice worker's retained `conversationId`, have it commit + re-fetch its branch into `<main_repo>`, and `--no-ff` re-merge into `factory/<sprint>-staging`.
     - Fall back to a staging-wide `factory-worker` on `factory/<sprint>-staging` only for cross-slice (`[staging]`) integration bugs.
   - If `attempt == 3` still fails, set `.factory/state.json` `phase: "ESCALATED_TO_HUMAN"`, `merge_gate.status: "FAIL"`, and present a concise triage report to the user.

7. **Stage 7 — Option A: Human Merge Gate (`merge_gate`):**
   - Verify working tree is clean on `factory/<sprint>-staging`.
   - Update `.factory/state.json`: `phase: "READY_FOR_MERGE"`, `merge_gate.status: "READY"`.
   - Present the branch topology (`factory/<sprint>-w*` + `factory/<sprint>-staging`), `git diff --stat main...factory/<sprint>-staging`, QA summary, and ask the user for explicit approval before running `git merge --no-ff factory/<sprint>-staging` into `main`.

8. **Stage 8 — Main Trunk Check & Retro (`trunk_check`):**
   - Immediately after human-approved `git merge --no-ff factory/<sprint>-staging` into `main`, set `state.nodes.trunk_check` to `LIVE` and run the repository's full post-merge regression check (unit tests + live UI/emulator regression suite if configured in `AGENTS.md`) on `main`.
   - Once trunk regression passes, call `update_factory_state` to transition `.factory/state.json` cleanly to `phase: "DONE"`, `trunk_check: {"status": "PASS"}`, `merge_gate: {"status": "PASS"}`, and ensure **zero** nodes remain stuck in `"LIVE"`.
   - **Token Ledger Archival:** Transitioning `phase` to `DONE` / `MERGED` / `COMPLETED` automatically writes sanitized sprint token totals (counts only, zero absolute paths or `transcript_path` fields) into `.factory/token_ledger.json` via `write_token_ledger` so cross-sprint trends stay intact. Inspect the 1-line summary bar, 4-tab details panel (`By stage`, `By agent`, `Rework & failures`, `Trend`), and the **Usage** drawer tab (session table + per-turn context window chart) in the Factory Monitor.
   - Pass `"story_updates": {"<STORY_ID>": {"status": "DONE"}}` so completed sprint stories lock into the `Done (main)` Kanban column, and pass `"tech_debt_notes": [...]` populated from Evaluator `non_blocking_notes` so minor follow-ups are logged into `.factory/backlog.json`.
   - If `retry_count > 0`, propose or record a concise root-cause guardrail lesson in workspace `AGENTS.md` before closing the sprint.

---

### Mode B: Deterministic Script Mode (`run_workflow`)
For unattended or script-driven orchestration using tier aliases (`pro` / `flash` / `inherit`), execute [factory_pipeline.py](./scripts/factory_pipeline.py) via `run_workflow`:

```json
{
  "ScriptPath": "~/.gemini/config/plugins/software-factory/skills/factory-sprint/scripts/factory_pipeline.py",
  "Description": "Run Gear 2 Software Factory sprint pipeline",
  "Args": {
    "sprint_id": "001",
    "feature_title": "Feature title",
    "goal": "Detailed goal and constraints",
    "worker_tier": "pro"
  }
}
```
