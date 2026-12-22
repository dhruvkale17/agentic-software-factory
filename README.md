# Software Factory v2.1 for Antigravity

A project-agnostic, zero-dependency, multi-agent **Software Factory** plugin for Antigravity. It turns single-repo or multi-module feature requests into spec-driven, branch-isolated, QA-verified sprints with real-time Kanban + DAG visibility and a strict human merge gate.

---

## Highlights

- **3-Gear Deterministic Router:** Automatically classifies every request with a mandatory routing stamp (`DIRECT`, `FAST`, `FACTORY`), supports human prefix overrides (`direct:`, `fast:`, `factory:`, `sprint:`), and auto-escalates `FAST` tasks to `FACTORY` after 1 verification failure.
- **8-Stage Self-Explanatory Pipeline (11-Node DAG):** From Pre-Sprint Ambiguity Gate & Shared Foundation to parallel feature slices, sequential `--no-ff` staging merges, parallel QA gates, Staff-Engineer two-stage review, human merge gate, and post-merge trunk regression & retro.
- **Hardware-Enforced Role Separation:**
  - `factory-worker`: branch-isolated implementation strictly inside `owned_writable_paths`.
  - `factory-verifier`: strictly **read-only** (`read_file`, `run_command`, `manage_task`) glob write-set auditor, compiler/linter, and guardrail enforcer.
  - `factory-tester`: isolated `Workspace: "share"` runner for unit/integration suites, UI tests, and blind `.factory/holdouts/` (test-directory write scope only).
  - `factory-evaluator`: strictly **read-only** (`read_file`, `run_command`) Staff Engineer executing Stage 1 Spec Compliance (short-circuit) -> Stage 2 Code Quality & Visual Review.
- **Blind Holdouts & Multimodal Visual QA:** Keeps `.factory/holdouts/` invisible to workers, prevents raw fixture leakage in failure reports, inspects generated UI screenshots (`.png`/`.jpg`) via multimodal `read_file`, and supports `browser` subagent checks for live web UIs.
- **Warm-Context Slice Rework (`MAX_RETRIES = 2`):** Evaluator tags `blocking_issues` by slice (`[w1]`, `[w2]`, `[w3]`, `[foundation]`, `[staging]`) so single-slice fixes resume the owning worker's `conversationId` via `send_message` without losing context.
- **Lifecycle Safety Hook & Zero-Token Telemetry:** `hooks.json` + `scripts/hook_guard_and_telemetry.py` enforce the Antigravity protojson hook contract, block destructive git commands (`git push --force`, `git branch -D main`), blind workers from `.factory/holdouts/`, and emit bounded JSONL telemetry to `.factory/events.jsonl`.
- **Dual-Mode Live Kanban + DAG Monitor:** Bundled zero-dependency MCP App (`ui/monitor.html`) for Antigravity's Side Pane & Global Sidebar, plus a standalone SSE-powered web dashboard (`bin/factory-monitor-web.py`).

---

## 8-Stage Pipeline Architecture

```text
  [1. Spec & Slice Plan] (orchestrator + Pre-Sprint Ambiguity Gate)
           |
           v
  [2. Shared Foundation] (foundation -> factory/<sprint>-staging)
           |
     +-----+-----+
     v     v     v
   [3A]  [3B]  [3C]      (up to 3 parallel workers in Workspace: "share")
   w1    w2    w3        (persisted via `git -C <main> fetch`, never force-pushed)
     +-----+-----+
           |
           v
  [4. Staging Merge]     (sequential `git merge --no-ff` -> staging; main untouched)
           |
     +-----+-----+
     v           v
  [5A. Verifier] [5B. Tester]  (inherit vs share -> zero build-lock contention)
     +-----+-----+
           |
           v
  [6. Spec & Code Review] (evaluator: Stage 1 Spec -> Stage 2 Quality + Visual QA)
           |               |-- REWORK (<=2x): warm `send_message` slice rework
           v
  [7. Human Merge Gate]   (Option A: READY_FOR_MERGE -> explicit human approval)
           |
           v
  [8. Main Trunk Check & Retro] (post-merge trunk tests -> DONE + tech-debt backlog)
```

---

## Per-Agent Model Routing

| Subagent | Role | `invoke_subagent` Model | `run_workflow` Tier | Tool Access |
| :--- | :--- | :--- | :--- | :--- |
| `factory-worker` | Implementation & Rework | `Gemini Hydrogen (High)` | `pro` (or `worker_tier`) | Read/Write/Shell/Search |
| `factory-verifier` | Stage 5A Build, Lint & Security | `Gemini Hydrogen (Medium)` | `flash` | **Read-Only** (`read_file`, `run_command`, `manage_task`) |
| `factory-tester` | Stage 5B Unit, Holdout & UI Tests | `Gemini Hydrogen (High)` | `pro` (or `flash`) | Test-Dirs Write + Shell |
| `factory-evaluator` | Stage 6 Staff Engineer Critic | `Gemini Carbon (Medium)` | `inherit` | **Read-Only** (`read_file`, `run_command`) |

---

## Installation

Clone this plugin directly into your Antigravity plugins directory:

```bash
git clone <repo-url> ~/.gemini/config/plugins/software-factory
```

Requirements: **Python 3.10+** and **Git** (zero external pip/npm dependencies).

---

## Quick Start

1. **Initialize any repository:**
   Ask Antigravity:
   > `Initialize the Software Factory for this repository`
   *(Runs `factory-init` to detect your stack, generate a concise `AGENTS.md`, and scaffold `.factory/state.json`, `.factory/specs/`, and `.factory/holdouts/`.)*

2. **Open the live Factory Monitor inside Antigravity:**
   Ask Antigravity:
   > `Open the Factory Monitor panel`
   *(Calls the `open_factory_monitor` MCP tool.)*

3. **Run an 8-stage sprint:**
   Prefix your prompt with `factory:` (or `sprint:`):
   > `factory: add OAuth2 token refresh with encrypted storage and settings toggle`

4. **Optional standalone web dashboard (SSE live updates):**
   ```bash
   python3 ~/.gemini/config/plugins/software-factory/bin/factory-monitor-web.py --workspace /path/to/repo
   ```
   Then open `http://127.0.0.1:4800` in your browser.

---

## Repository Structure

```text
software-factory/
├── AGENTS.md                         # Contributor & QA operational guardrails
├── LICENSE                           # MIT License
├── README.md                         # Project documentation
├── plugin.json                       # Antigravity plugin manifest (v2.1.0)
├── hooks.json                        # PreToolUse / PostToolUse / Stop hook wiring
├── mcp_config.json                   # Stdio MCP server configuration
├── agents/                           # Role-isolated subagent definitions
│   ├── factory-worker.md
│   ├── factory-verifier.md
│   ├── factory-tester.md
│   └── factory-evaluator.md
├── rules/
│   └── AGENTS.md                     # Global Orchestrator rules (3-Gear + 8-Stage DAG)
├── skills/
│   ├── factory-init/SKILL.md         # Repo bootstrapper skill
│   └── factory-sprint/
│       ├── SKILL.md                  # Mode A (Orchestrator) & Mode B (Workflow)
│       └── scripts/factory_pipeline.py
├── scripts/
│   └── hook_guard_and_telemetry.py   # Protojson safety guard & .factory/events.jsonl logger
├── bin/
│   ├── factory_snapshot.py           # Shared state, backlog, git diff & snapshot engine
│   ├── factory-monitor-mcp.py        # JSON-RPC 2.0 MCP App server
│   └── factory-monitor-web.py        # Standalone HTTP + SSE live monitor server
└── ui/
    └── monitor.html                  # Self-contained Kanban + 11-node DAG UI
```

---

## Token Observability

Software Factory v2.1 adds exact, zero-overhead token observability directly inside the Pipeline DAG monitor, powered by Antigravity's on-disk `transcript.jsonl` logs rather than agent self-reporting. No dollar estimates are shown—only exact token counts and quota share.

### What Is Captured

- From each session's `PLANNER_RESPONSE` transcript lines: `model`, `input_tokens`, `cache_read_tokens`, `output_tokens`, `created_at`, `step_index`, and `tool_calls`.
- Cached in memory by `(path, mtime_ns, size)` so repeated dashboard refreshes stay fast, and malformed lines or missing optional keys are tolerated without crashing.
- Tokens spent by failed (e.g., `RESOURCE_EXHAUSTED`) and resumed (`send_message`) agents remain attributed so rework and quota loss are never hidden.

### Privacy Model

- **Zero Path Leakage:** Absolute `transcript_path` values are stored **only** in the gitignored runtime registry `.factory/usage_sessions.json` (written atomically via a `.tmp` swap by `scripts/hook_guard_and_telemetry.py`).
- **Counts Only Elsewhere:** Snapshots (`usage`), `.factory/state.json`, and the archived cross-sprint `.factory/token_ledger.json` store aggregated counts and conversation IDs only—never `transcript_path`, `logAbsoluteUri`, `file://` URIs, or personal home paths.
- **Fail-Soft & Self-Contained:** Any parsing or registry error fails soft with `usage.available: false` (hooks keep their exact protojson contract and `<50 ms` budget). All charts render as inline SVG/CSS with zero external network requests, working inside the MCP App `default-src 'none'` CSP.

### Lenses & 3-Level Drill-Down

A collapsible **Usage HUD** docked above the 11-node DAG displays a KPI strip (`Fresh Burn`, `Total Context`, `Cache Hit %`, `Turns`, `Rework %`, `Tokens/Point`), a global **Fresh Burn / Total Context** toggle (defaulting to **Fresh Burn**), and five overview lenses:

- **By Stage:** Horizontal stacked bars across DAG stages, plus per-node token badges (`12.4k tok · 5t`) and heat bars (amber tint when rework occurs).
- **By Agent:** Ranked Agent Leaderboard (Orchestrator included) labeled `Role · Model · Attempt` with `DONE` / `FAILED` / `RESUMED` / `RUNNING` status chips.
- **By Activity:** `Dev` vs `Test` vs `Verify` vs `Review` vs `Orchestration` donut and stacked bar.
- **By Story:** Bars sized by tokens, colored by tokens-per-point, showing direct vs allocated ("shared") split.
- **By Sprint:** Cross-sprint trend bars combining archived `.factory/token_ledger.json` history with the active sprint plus a tokens-per-point line.

Clicking any bar, segment, or DAG node opens the **Token Usage** drawer tab with breadcrumb navigation:

- **Level 1 (Overview):** Usage HUD, lens view, and node badges/heat bars on the Pipeline DAG.
- **Level 2 (Focused Drill-Down):** Attempt comparison (`First pass` vs `Retry 1` vs `Retry 2`), session table, story ledger table, Activity × Sprint heatmap, and model-tier quota panel.
- **Level 3 (Per-Session Detail):** Turn-by-turn context staircase (stacked cache/fresh input with output line and hover tooltip), turn-to-tool attribution table, and top-5 context-jump turns.

### The 12 Catalog Charts

Inside the **Token Usage** drawer tab (**More charts**), all 12 inline SVG catalog charts are rendered from the same fact table:

1. **Rework tax waterfall** — First-pass cost plus each retry stacked by stage.
2. **Cumulative burn timeline** — Cumulative token burn over wall-clock time with phase bands.
3. **Cache efficiency by agent** — Cache hit % per agent to spot cold starts vs warm rework.
4. **Cost-per-story-point scatter** — Story points (X) vs tokens (Y) to highlight estimation outliers.
5. **Context growth curve vs window** — Per-session context growth plotted against each model's context window (`model_windows`).
6. **Output-to-input ratio** — Compares output vs input per agent to flag verbose prompts or bloated reads.
7. **Quota burn-down by model tier** — Cumulative per-tier consumption against an in-memory user-editable budget.
8. **Failed-agent cost** — Tokens spent by errored or replaced agents (e.g., `RESOURCE_EXHAUSTED` runs).
9. **Gate efficiency** — `verifier`, `tester`, and `evaluator` spend compared against defects caught.
10. **Retry heat strip** — Sprint × stage matrix highlighting retry counts and token churn.
11. **Tool cost ranking** — Fresh-input tokens attributed to each tool call (`read_file`, `run_command`, etc.).
12. **Orchestrator vs workers share** — Coordination overhead vs implementation spend per sprint.

### How Attribution Works

- **Orchestrator & Nested Spawns:** The session containing `invoke_subagent` calls (or earliest-seen session) is marked `is_orchestrator: true` (`role: "Orchestrator"`, `node: "orchestrator"`). Child and nested subagents are resolved recursively from `invoke_subagent` tool calls and the following `conversationId` / `logAbsoluteUri` step, with cycle guards.
- **Status Detection:** `FAILED` when a child transcript ends in a `RESOURCE_EXHAUSTED`/`ERROR` marker (or parent logs an error for it); `RESUMED` when the parent sends `send_message` to that agent after completion; `RUNNING` when modified within the last 120s without a final response; otherwise `DONE`.
- **Activity & Attempt Mapping:** `foundation`, `worker_1..3`, and rework map to **Dev**; `tester` and `trunk_check` to **Test**; `verifier` to **Verify**; `evaluator` to **Review**; `orchestrator` to **Orchestration**. Attempt is `retry_count + 1` at session start (or `1` when not in `REWORK`).
- **Story Allocation (Direct + Shared):** Stories join on `(sprint_id, node)`. Worker-node spend is **direct**; shared nodes (`orchestrator`, `verifier`, `tester`, `evaluator`, `trunk_check`, `staging_merge`) are allocated pro-rata across the sprint's stories by story `points` (equal split if all stories have `0` points), giving any integer rounding remainder to the largest-points story so sums stay exact.
- **Tool Attribution:** Each turn's `fresh_input` is attributed to the tool call(s) emitted by the immediately preceding turn that produced that input.
- **Model Display Names:** Standard IDs map cleanly (e.g., `gemini-4-carbon-high` → `Carbon (High)`, `gemini-4-hydrogen-medium` → `Hydrogen (Medium)`), with title-cased fallback for other IDs.

### FAQ: Fresh Burn vs Total Context

- **What is Fresh Burn?** `input_tokens + output_tokens`. This is the **default** view because it highlights newly billed/processed prompt tokens and generated output without being drowned out by prompt caching.
- **What is Total Context?** `input_tokens + cache_read_tokens + output_tokens`. Prompt cache reads often make up 80–90% of a long session's context, so toggle to **Total Context** when diagnosing context-window pressure or cache behavior.
- **How is Cache Hit % calculated?** `round(100 * cache_read / (fresh_input + cache_read), 1)`, returning `0.0` when the denominator is `0`.

### Limitations

- Depends on Antigravity exposing on-disk `transcript.jsonl` files and hook metadata (`conversationId`, `transcriptPath`, `modelName`). Legacy workspaces or runs without transcript access display **No usage data yet** (`usage.available: false`).
- `defects_caught` in **Gate efficiency** is best-effort from failing checks/blocking issues recorded in `.factory/state.json` (`0` when unavailable).
- The quota budget entered in **Quota burn-down by model tier** stays in browser memory only and is not persisted.
- Historical trends in `.factory/token_ledger.json` are recorded when a sprint transitions to `DONE` / `MERGED` / `COMPLETED`; earlier unarchived sprints do not retroactively appear unless recorded.

---

## Running Self-Tests

Verify Python syntax compilation across all scripts and run the stdlib unit test suite:

```bash
python3 -m py_compile bin/*.py scripts/*.py skills/factory-sprint/scripts/*.py
python3 -m unittest discover -s tests -v
```

---

## License

Released under the [MIT License](LICENSE).
