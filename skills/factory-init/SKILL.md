---
name: factory-init
description: >-
  Initialize the Software Factory in any new or existing repository. Sets up
  local Git on main if missing, detects the tech stack, generates a concise
  repo-root AGENTS.md, initializes .factory/ (state.json, specs/, holdouts/),
  and updates .gitignore.
---

# Factory Init

Use this skill to bootstrap any repository for Gear 1 / Gear 2 Software Factory orchestration and live monitoring.

## Procedure

1. **Ensure Git Repository on `main`:**
   - Run `git rev-parse --is-inside-work-tree` in the workspace root.
   - If not inside a Git repository, initialize one with `git init -b main`.
   - If initialized on a different default branch with no commits yet, rename to `main` (`git branch -M main`).

2. **Detect Tech Stack:**
   Inspect the repository root for manifests:
   - `build.gradle.kts` / `build.gradle` -> Android / Kotlin / JVM (Gradle)
   - `package.json` -> TypeScript / JavaScript / Node / Web
   - `pyproject.toml` / `requirements.txt` -> Python
   - `Cargo.toml` -> Rust
   - `go.mod` -> Go
   - If the folder is empty or ambiguous, ask the user which stack and build/test commands they intend to use before writing `AGENTS.md`.

3. **Create Concise Repo-Root `AGENTS.md` (~20–30 lines):**
   If `AGENTS.md` does not exist yet (or ask before overwriting an existing one), generate it with these exact sections:
   - **Project & Stack:** concise 1–2 line summary
   - **Verify Command:** exact build/lint/typecheck command (e.g. `./gradlew assembleDebug lintDebug`, `npm run build && npm run lint`, `pytest`, `cargo check`)
   - **Test Command:** exact unit/integration test command
   - **Shared Hotspots (Phase 0 Only):** manifests, lockfiles, DB schemas, shared core interfaces
   - **Domain & Security Guardrails:** concrete rules enforced by `factory-verifier` and `factory-evaluator`

4. **Scaffold `.factory/` & `.gitignore`:**
   - Create `.factory/specs/.gitkeep` and `.factory/holdouts/.gitkeep`.
   - Create `.factory/state.json` initialized to `IDLE` on `sprint_id: "001"` using the **11-node v2 Factory Monitor schema** (`project`, `sprint_id`, `feature_title`, `gear`, `phase`, `retry_count`, `max_retries`, `staging_branch`, `base_branch`, `updated_at`, and `nodes`: `orchestrator`, `foundation`, `worker_1`, `worker_2`, `worker_3`, `staging_merge`, `verifier`, `tester`, `evaluator`, `merge_gate`, `trunk_check`).
   - Create `.factory/backlog.json` (if missing) initialized with `{"sprints": [], "stories": [], "updated_at": "<ISO-8601>"}` for Kanban story tracking and `TD-XX` tech-debt capture.
   - Append `.factory/events.jsonl`, `.factory/worktrees/`, `.factory/usage_sessions.json`, and `.factory/token_ledger.json` to `.gitignore` if not already present (`.factory/usage_sessions.json` stores local transcript paths and must never be committed).

5. **Register Workspace & Verify:**
   - If the `update_factory_state` MCP tool is available, call it once with the workspace path and initial `IDLE` state so the workspace appears in the Factory Monitor switcher.
   - Verify `git status` is clean or ready for initial commit.
