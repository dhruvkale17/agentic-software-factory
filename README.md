# Software Factory v2.0 for Antigravity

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
├── plugin.json                       # Antigravity plugin manifest (v2.0.0)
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

## Running Self-Tests

Verify Python syntax compilation across all scripts and run the stdlib unit test suite:

```bash
python3 -m py_compile bin/*.py scripts/*.py skills/factory-sprint/scripts/*.py
python3 -m unittest discover -s tests -v
```

---

## License

Released under the [MIT License](LICENSE).
