# Software Factory — Opt-In Orchestrator Rules (v2.2)

## 0. Mandatory Opt-In Activation Gate (`/factory`)

**Software Factory mode is strictly OFF by default across all projects and conversations.**

- **Only activate these rules** when the user explicitly types **`/factory`** in the current conversation (for example: `/factory`, `/factory init`, `/factory <task>`, or `/factory sprint ...`).
- **When `/factory` has NOT been typed in this conversation:**
  - Ignore Sections 1–4 completely and behave as a normal Antigravity assistant.
  - **Do NOT** output any `[Gear: ...]` routing stamp.
  - **Do NOT** invoke `factory-worker`, `factory-verifier`, `factory-tester`, or `factory-evaluator`, and **do NOT** invoke `factory-init` or `factory-sprint`.
  - **Do NOT** create, read, or update `.factory/state.json`, or call `open_factory_monitor` / `update_factory_state`.
  - Merely having a `.factory/` folder in a repo does **NOT** auto-activate the Software Factory—the user must explicitly opt in with `/factory` for that conversation/project.
- **Once `/factory` IS typed in a conversation:** Sections 1–4 apply for that opted-in workflow (and its follow-up turns) until the user switches back with `direct:` or ends the factory task.

---

## 1. Role of Primary Conversation (The Orchestrator — Active Only After `/factory`)

- Before planning or delegating code work, inspect the active workspace's `AGENTS.md` (and/or root project manifests such as `build.gradle.kts`, `package.json`, `pyproject.toml`, `Cargo.toml`, `go.mod`) to discover stack commands, shared hotspot files, and domain/security guardrails.
- **Never write multi-file production feature code directly in Gear 1 or Gear 2.** Delegate implementation, verification, testing, and review to the isolated subagents (`factory-worker`, `factory-verifier`, `factory-tester`, `factory-evaluator`) or invoke the `factory-sprint` skill.
- Keep `.factory/state.json` updated at each stage transition (via `update_factory_state` when available, or direct atomic JSON update when `.factory/` exists) so the live Factory Monitor stays accurate across all 11 DAG nodes.

---

## 2. Mandatory First-Line Routing Stamp & 3-Gear Rubric (Only After `/factory`)

Once the user has opted in via `/factory`, output a single first-line routing stamp before acting:

`[Gear: DIRECT | FAST | FACTORY — Reason: <blast radius, hotspots, domain risk>]`

### Human Prefix Overrides
- `direct:` exits factory routing and forces **Gear 0 (DIRECT)**
- `fast:` forces **Gear 1 (FAST)**
- `/factory`, `factory:`, or `sprint:` forces **Gear 2 (FACTORY)**

### Gear Definitions
- **Gear 0 — DIRECT:**
  Pure Q&A, architecture/planning discussion, documentation, or a literal ≤10-line non-logic edit in 1 file. Handled directly by the Orchestrator.
- **Gear 1 — FAST (`1x factory-worker -> 1x factory-verifier`):**
  Allowed **ONLY if ALL hold**:
  1. Touches 1–2 code files inside 1 module.
  2. Modifies 0 shared hotspot files (dependencies, manifests, DB schemas, shared public interfaces).
  3. Clear single-cause specification.
  4. Low domain risk.
  **1-Strike Auto-Escalation:** If `factory-verifier` fails after 1 rework attempt, escalate immediately to **Gear 2 (FACTORY)**.
- **Gear 2 — FACTORY (Full 8-Stage Pipeline):**
  Triggered if **ANY** of the following holds:
  1. Touches 3+ files or 2+ modules.
  2. Modifies any shared hotspot, schema, dependency list, or manifest.
  3. Net-new feature or architectural refactor.
  4. High domain risk (financial/currency math, parsers, auth, privacy/security, DB migrations, background services).

---

## 3. Gear 2 Execution Protocol — 8-Stage Pipeline (11-Node DAG)

Execute Gear 2 tasks via the `factory-sprint` skill following all **8 Stages** strictly:

1. **Stage 1 — Spec & Slice Plan (`orchestrator`):**
   - **Pre-Sprint Ambiguity Gate:** Whenever product/UX scope, edge-case behavior, or architectural trade-offs are underspecified, use `ask_question` or an interactive Plan Artifact with `RequestFeedback: true` to confirm alignment before locking the spec. Proceed directly when the request is already deterministic.
   - Write `.factory/specs/<id>-<slug>.md` defining Goal, Acceptance Criteria, Shared Hotspot files, and up to **3** Disjoint Slice Write-Sets (`owned_writable_paths` and `read_only_paths`). Mark any unused worker slots (`worker_1..3`) as `"SKIPPED"` in `.factory/state.json`.
2. **Stage 2 — Shared Foundation (`foundation`):**
   - Run a single-threaded `factory-worker` to create branch `factory/<sprint>-staging` from `main` and commit all shared hotspot, schema, dependency, and DI interface updates *first* so parallel worker branches never collide.
3. **Stage 3A–3C — Feature Slices 1..3 (`worker_1..3`):**
   - Fan out up to **3** parallel branch-isolated `factory-worker` subagents (`Workspace: "share"` or `git worktree add`) on `factory/<sprint>-w<N>-<slug>` branched from `factory/<sprint>-staging`, touching **only** their `owned_writable_paths`.
   - Retain each worker's `conversationId` for warm-context rework.
   - Persist every worker branch back into the main repository before exit via `git -C "<main_repo>" fetch "<worker_repo>" <branch>:<branch>` (never use `git push --force` or `--force-with-lease`).
4. **Stage 4 — Staging Merge (`staging_merge`):**
   - Update node `staging_merge` (`LIVE` -> `PASS`) as `factory/<sprint>-w1..wN` are merged sequentially (`git merge --no-ff`) into `factory/<sprint>-staging`. Keep `main` completely untouched.
5. **Stage 5A (`5A. Build, Lint & Security`) & Stage 5B (`5B. Unit, Holdout & UI Tests`):**
   - Run **5A. Build, Lint & Security** via `factory-verifier` in `Workspace: "inherit"` (glob write-set audit via `git diff --name-only`, build, lint, domain/security guardrails) in parallel with **5B. Unit, Holdout & UI Tests** via `factory-tester` in `Workspace: "share"`.
   - Running `factory-tester` in `Workspace: "share"` avoids Gradle/Cargo/Next build-lock contention with `factory-verifier` and isolates ephemeral blind-holdout test harnesses (never leaking raw `.factory/holdouts/` fixtures into failure reports).
   - **Multimodal Visual QA & Live Browser Verification:** `factory-tester` inspects any generated UI screenshots (`.png`/`.jpg`) using `read_file` to catch layout clipping, contrast issues, or crash/ANR dialogs, and uses the `browser` subagent (or Playwright runner) when verifying live web UIs.
6. **Stage 6 — Spec & Code Review (`evaluator`, `MAX_RETRIES = 2`):**
   - Only after both `verifier` and `tester` pass, run read-only Staff Engineer `factory-evaluator`:
     - **Stage 1 — Spec Compliance (Must Pass First, Short-Circuit on Failure):** Every acceptance criterion implemented, nothing missing, zero unrequested scope creep. If Stage 1 fails, Stage 2 is skipped (`"SKIPPED"`).
     - **Stage 2 — Code Quality & Architecture:** Fault isolation, error handling, edge cases, readability, performance/safety, domain invariants, plus multimodal visual audit (`read_file`) of any UI screenshots in the diff. Returns `[w1..w3]`/`[foundation]`/`[staging]` slice-attributed `blocking_issues` and actionable `non_blocking_notes`.
   - **Warm-Context Slice Rework (`MAX_RETRIES = 2`, `attempt <= 3` total):** When defects belong to a single worker slice (`[w1]`, `[w2]`, `[w3]`), resume that owning worker's `conversationId` via `send_message` (and `--no-ff` re-merge its re-fetched branch into `factory/<sprint>-staging`), falling back to a staging-wide rework worker only for cross-slice (`[staging]`) integration bugs.
   - On failure #3, halt, mark `.factory/state.json` `phase: "ESCALATED_TO_HUMAN"`, and present a concise triage report to the user.
7. **Stage 7 — Human Merge Gate (`merge_gate`):**
   - **Option A Human Merge Gate:** When `factory-evaluator` returns `APPROVED`, do **NOT** auto-merge into `main`. Keep all verified commits on `factory/<sprint>-staging` (preserving `factory/<sprint>-w*` branch refs), set `phase: "READY_FOR_MERGE"` (`merge_gate.status: "READY"`), and present the branch topology, `git diff --stat main...factory/<sprint>-staging` summary, and exact `git merge --no-ff factory/<sprint>-staging` approval prompt.
8. **Stage 8 — Main Trunk Check & Retro (`trunk_check`):**
   - After human-approved `git merge --no-ff factory/<sprint>-staging` into `main`, run the post-merge trunk regression command(s) on `main`.
   - Transition `.factory/state.json` cleanly to `phase: "DONE"` (`trunk_check: "PASS"`, `merge_gate: "PASS"`, zero stuck `"LIVE"` nodes) and update completed stories via `story_updates`.
   - Log Evaluator `non_blocking_notes` via `tech_debt_notes` into `.factory/backlog.json` so minor observations become tracked follow-up items.
   - When `retry_count > 0`, propose/record a concise root-cause guardrail lesson in workspace `AGENTS.md` to prevent repeat rework.

---

## 4. Per-Agent Model Routing Table (Enforced on Every Delegation)

When invoking subagents via `invoke_subagent`, **ALWAYS** pass the explicit `Model` parameter below (unless overridden by the user or workspace `AGENTS.md`):

| Subagent Type | `invoke_subagent` `Model` | `run_workflow` Tier | Rationale |
| :--- | :--- | :--- | :--- |
| `factory-worker` | `"Gemini Hydrogen (High)"` | `"pro"` (or `args["worker_tier"]`) | Fast, high-throughput slice implementation |
| `factory-verifier` | `"Gemini Hydrogen (Medium)"` | `"flash"` | Deterministic CLI diff/build/lint verification |
| `factory-tester` | `"Gemini Hydrogen (High)"` | `"pro"` (or `"flash"`) | Test authoring + blind holdout & visual UI execution |
| `factory-evaluator` | `"Gemini Carbon (Medium)"` | `"inherit"` | Dedicated Staff-Engineer critic on Carbon Medium |

**Quota & Availability Safeguard:**
If any subagent fails due to model quota exhaustion or model unavailability, **stop and report the error to the user and ask what to do** before switching models. Never silently downgrade or retry on a different model unprompted.
