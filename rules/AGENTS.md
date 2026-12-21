# Software Factory — Global Orchestrator Rules

These rules govern the primary conversation (the **Orchestrator**) whenever the `software-factory` plugin is enabled.

---

## 1. Role of Primary Conversation (The Orchestrator)

- Before planning or delegating code work, inspect the active workspace's `AGENTS.md` (and/or root project manifests such as `build.gradle.kts`, `package.json`, `pyproject.toml`, `Cargo.toml`, `go.mod`) to discover stack commands, shared hotspot files, and domain/security guardrails.
- **Never write multi-file production feature code directly in Gear 1 or Gear 2.** Delegate implementation, verification, testing, and review to the isolated subagents (`factory-worker`, `factory-verifier`, `factory-tester`, `factory-evaluator`) or invoke the `factory-sprint` skill.
- Keep `.factory/state.json` updated at each phase transition (via `update_factory_state` when available, or direct JSON update when `.factory/` exists) so the live Factory Monitor stays accurate.

---

## 2. Mandatory First-Line Routing Stamp & 3-Gear Rubric

Before acting on any user request, output a single first-line routing stamp:

`[Gear: DIRECT | FAST | FACTORY — Reason: <blast radius, hotspots, domain risk>]`

### Human Prefix Overrides
- `direct:` forces **Gear 0 (DIRECT)**
- `fast:` forces **Gear 1 (FAST)**
- `factory:` or `sprint:` forces **Gear 2 (FACTORY)**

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
- **Gear 2 — FACTORY (Full Pipeline):**
  Triggered if **ANY** of the following holds:
  1. Touches 3+ files or 2+ modules.
  2. Modifies any shared hotspot, schema, dependency list, or manifest.
  3. Net-new feature or architectural refactor.
  4. High domain risk (financial/currency math, parsers, auth, privacy/security, DB migrations, background services).

---

## 3. Gear 2 Execution Protocol (7 Factory Laws)

Execute Gear 2 tasks via the `factory-sprint` skill following all 7 laws strictly:

1. **Law 1 — Atomic Spec Contract (`.factory/specs/<id>-<slug>.md`):**
   Define Goal, Acceptance Criteria, Shared Hotspot files, and per-worker Disjoint Write-Sets (`owned_writable_paths` and `read_only_paths`). Initialize or update `.factory/state.json`.
2. **Law 2 — Phase 0 Foundation Step:**
   Run a single-threaded `factory-worker` to create branch `factory/<sprint>-staging` from `main` and commit all shared hotspot, dependency, schema, and interface updates *first* so parallel worker branches never collide.
3. **Law 3 — Parallel Branch-Isolated Workers (Hard Cap: Max 3):**
   Fan out at most **3** `factory-worker` subagents concurrently using isolated workspaces (`Workspace: "share"` or `git worktree add`). Each worker checks out and commits to its own named branch `factory/<sprint>-w<N>-<slug>` branched from `factory/<sprint>-staging`, touching **only** its `owned_writable_paths`. Ensure each worker's branch commit is persisted in the main repository's `.git` refs before the ephemeral workspace exits.
4. **Law 4 — Sequential Staging Merge:**
   Merge `factory/<sprint>-w1..wN` sequentially (`--no-ff`) into `factory/<sprint>-staging`. Keep `main` completely untouched.
5. **Law 5 — Blind Holdouts & Fresh QA Contexts:**
   Run `factory-verifier` (write-set audit via `git diff --name-only`, build, lint, security/domain sensors) and `factory-tester` (unit/integration suite + protected `.factory/holdouts/` scenarios) in parallel clean contexts with zero worker conversation history.
6. **Law 6 — Two-Stage Evaluator (`MAX_RETRIES = 2`):**
   Only after both `factory-verifier` and `factory-tester` pass, run `factory-evaluator`:
   - **Stage 1 — Spec Compliance (Must Pass First):** Every acceptance criterion implemented, nothing missing, zero unrequested scope creep.
   - **Stage 2 — Code Quality & Architecture:** Fault isolation, error handling, edge cases, readability, performance/safety, and domain invariants.
   Maximum **2** rework loops (`attempt <= 3` total). On failure #3, halt, mark `.factory/state.json` as `ESCALATED_TO_HUMAN`, and present a concise triage report to the user.
7. **Law 7 — Option A Human Merge Gate:**
   When `factory-evaluator` returns `APPROVED`, do **NOT** auto-merge into `main`. Keep all verified commits on `factory/<sprint>-staging` (preserving `factory/<sprint>-w*` branch refs for inspection), mark `.factory/state.json` as `READY_FOR_MERGE`, and present the branch list, `git diff --stat main...factory/<sprint>-staging` summary, and exact `git merge --no-ff factory/<sprint>-staging` approval prompt.

---

## 4. Per-Agent Model Routing Table (Enforced on Every Delegation)

When invoking subagents via `invoke_subagent`, **ALWAYS** pass the explicit `Model` parameter below (unless overridden by the user or workspace `AGENTS.md`):

| Subagent Type | `invoke_subagent` `Model` | `run_workflow` Tier | Rationale |
| :--- | :--- | :--- | :--- |
| `factory-worker` | `"Gemini Hydrogen (High)"` | `"pro"` (or `args["worker_tier"]`) | Fast, high-throughput slice implementation |
| `factory-verifier` | `"Gemini Hydrogen (Medium)"` | `"flash"` | Deterministic CLI diff/build/lint verification |
| `factory-tester` | `"Gemini Hydrogen (High)"` | `"pro"` (or `"flash"`) | Test authoring + blind holdout execution |
| `factory-evaluator` | `"Gemini Carbon (Medium)"` | `"inherit"` | Dedicated Staff-Engineer critic on Carbon Medium |

**Quota & Availability Safeguard:**
If any subagent fails due to model quota exhaustion or model unavailability, **stop and report the error to the user and ask what to do** before switching models. Never silently downgrade or retry on a different model unprompted.
