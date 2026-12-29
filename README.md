# Software Factory v2.2 for Antigravity

A project-agnostic, zero-dependency, multi-agent **Software Factory** plugin for Antigravity. It turns single-repo or multi-module feature requests into spec-driven, branch-isolated, QA-verified sprints with real-time Kanban + DAG visibility and a strict human merge gate.

---

## Highlights

- **Opt-In `/factory` Activation & 3-Gear Deterministic Router:** Stays strictly off by default across repos until you type `/factory`, then classifies every request with a mandatory routing stamp (`DIRECT`, `FAST`, `FACTORY`), supports human prefix overrides (`direct:`, `fast:`, `factory:`, `sprint:`), and auto-escalates `FAST` tasks to `FACTORY` after 1 verification failure.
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
   Opt in with `/factory` (or prefix with `factory:` / `sprint:` once opted in):
   > `/factory add OAuth2 token refresh with encrypted storage and settings toggle`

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
├── plugin.json                       # Antigravity plugin manifest (v2.2.0)
├── hooks.json                        # PreToolUse / PostToolUse / Stop hook wiring
├── mcp_config.json                   # Stdio MCP server configuration
├── agents/                           # Role-isolated subagent definitions
│   ├── factory-worker.md
│   ├── factory-verifier.md
│   ├── factory-tester.md
│   └── factory-evaluator.md
├── rules/
│   └── AGENTS.md                     # Opt-in /factory Orchestrator rules (3-Gear + 8-Stage DAG)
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

Software Factory v2.2 provides concise, exact token observability directly inside the Pipeline DAG monitor, powered by Antigravity's on-disk `transcript.jsonl` logs rather than agent self-reporting. No dollar amounts are shown—only exact token counts and quota share.

### Simplified v2.2 UI

- **1-Line Summary Bar (Collapsed by Default):** Docked above the 11-node DAG, showing `<sprint> · <N> uncached tokens · <X>% cache hit rate · <Y>% rework & failed runs`. Clicking the rework figure jumps straight to **Rework & failures**; clicking the summary line expands or collapses the details panel.
- **4 Details Tabs:** Collapsible via the summary line, clicking the active tab again, or pressing `Esc`:
  - **By stage:** Horizontal stacked bars colored by activity (`Develop`, `Verify`, `Test`, `Review`, `Orchestrate`) plus amber rework and red failed segments, paired with concise token badges and bars on each DAG node.
  - **By agent:** Ranked bars (`Orchestrator` included) with `Done` / `Failed` / `Resumed` / `Running` status chips, model and cache hit rate tooltips, and failure reasons for `Failed` runs.
  - **Rework & failures:** Breakdown bar and list of failed runs and rework attempts (`attempt >= 2` or `REWORK` phase, excluding replacement runs), matching the exact percentage of uncached tokens on the summary line.
  - **Trend:** Per-sprint uncached tokens and tokens per story point (combining archived `.factory/token_ledger.json` history with the active sprint), plus a compact in-memory quota threshold input.
- **Single `Usage` Drawer:** Clicking a DAG node or stage/agent bar opens the **Usage** drawer tab with a session table (`Agent`, `Model`, `Status`, `LLM calls`, `Uncached tokens`, `Cache hit %`) and a per-turn context window chart (`input + cache_read`, largest jumps highlighted, hovering shows the preceding tool call(s)). Clicking the same stage/bar again or pressing `Esc` closes the drawer.
- **Conditional Quota Banner:** Appears only when your configured in-memory **Quota used** threshold is exceeded.

### Privacy & Hook Latency

- **Gitignore-Guarded Registry:** `scripts/hook_guard_and_telemetry.py` stores absolute `transcript_path` values only in `.factory/usage_sessions.json` (written atomically via a `.tmp` swap) and **skips** writing `.factory/usage_sessions.json` inside a Git repository unless the path is gitignored (`factory-init` appends `.factory/usage_sessions.json` and `.factory/token_ledger.json` to `.gitignore` automatically).
- **Counts Only Elsewhere:** Snapshots (`usage`), `.factory/state.json`, and archived `.factory/token_ledger.json` store aggregated counts and conversation IDs only—never `transcript_path`, `logAbsoluteUri`, `file://` URIs, or home paths.
- **Fail-Soft & Self-Contained:** Parse or registry errors fail soft with `usage.available: false`. Realistic end-to-end hook latency is **`~60 ms` per hook call (including Python interpreter startup)**. All charts render as inline SVG/CSS with zero external network requests, working inside the MCP App `default-src 'none'` CSP.

### Terminology Glossary

| Label | Meaning / Definition |
| :--- | :--- |
| **Uncached tokens** | `input_tokens + output_tokens` — new prompt tokens plus generated tokens (excludes cache reads). |
| **Total processed** | `input_tokens + cache_read_tokens + output_tokens` — all tokens processed by the model. |
| **Cache hit rate** | `round(100 * cache_read / (input + cache_read), 1)` — share of prompt tokens served from cache (`0.0%` when `0`). |
| **Rework & failed runs** | `(failed_tokens + rework_tokens) / uncached_tokens` as a percentage (`Failed` runs plus `attempt >= 2` / `REWORK` attempts; replacement runs are excluded). |
| **Tokens per story point** | Uncached tokens divided by story points (estimate-based; compare within one project only). |
| **LLM calls** | Individual `PLANNER_RESPONSE` model requests in a session. |
| **Develop / Verify / Test / Review / Orchestrate** | Activity categories: `Verify` = Stage 5A static checks (build, lint, security); `Test` = Stage 5B + Stage 8 executed tests; `Review` = Stage 6 evaluation; `Develop` = foundation/workers/rework; `Orchestrate` = coordinator/merge gate. |
| **Done / Failed / Resumed / Running** | Agent run statuses: `Resumed` = same agent continued via `send_message`; `Failed` shows cause (e.g., 429 quota). |
| **Orchestrator** | Primary coordinator session spawning subagents and running the 8-stage pipeline. |
| **Quota used** | Share of the user-entered in-memory token quota threshold consumed by the active sprint. |
| **Holdout** | Hidden acceptance tests under `.factory/holdouts/` that implementation workers cannot see or access. |
| **Trunk check** | Stage 8 post-merge regression verification run on `main`. |

### Attribution & Limitations

- **Single Fact Table:** All summaries, stage bars, agent rows, and synthetic demo data derive from the same session/turn fact table so totals reconcile exactly. Model IDs normalize generically to `<Family> <Version> (<Tier>)` (e.g., `gemini-4-carbon-high` -> `Carbon (High)`, `claude-sonnet-5-5-medium` -> `Claude Sonnet 5.5 (Medium)`).
- **Story Points Are Estimate-Based:** Tokens per story point depends on team story point estimates and is meaningful only when comparing sprints within the same project.
- **Replacement Runs Are Not Rework:** A new run spawned after a 429/error at `retry_count == 0` outside the `REWORK` phase is counted as normal work unless it itself fails (`Failed`), preventing double-counting.
- **Heuristics:** `Running` status uses a 120s transcript file-modification recency heuristic, and per-turn tool attribution assigns each turn's new input delta to the preceding turn's tool call(s) as an estimate.
- **In-Memory Quota & Transcript Dependency:** The quota threshold lives in browser memory only and is not persisted across reloads. Observability depends on Antigravity exposing on-disk `transcript.jsonl` logs and hook metadata; historical trends are appended to `.factory/token_ledger.json` when a sprint transitions to `DONE` / `MERGED` / `COMPLETED`.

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
