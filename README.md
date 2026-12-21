# Software Factory Plugin for Antigravity

A project-agnostic, multi-agent Software Factory plugin featuring:

- **3-Gear Deterministic Router** (`DIRECT`, `FAST`, `FACTORY`) with human prefix overrides (`direct:`, `fast:`, `factory:`, `sprint:`) and 1-strike Fast-to-Factory auto-escalation.
- **7 Factory Laws**: Atomic spec contracts, Phase 0 Foundation hotspot locking, up to 3 parallel branch-isolated `factory-worker` agents, sequential staging merges into `factory/<sprint>-staging`, parallel clean-context `factory-verifier` + blind-holdout `factory-tester`, Two-Stage `factory-evaluator` (`MAX_RETRIES = 2`), and **Option A Human Merge Gate** (`main` is never auto-merged).
- **Per-Agent Model Routing**: `factory-worker` and `factory-tester` on `Gemini Hydrogen (High)`, `factory-verifier` on `Gemini Hydrogen (Medium)`, and `factory-evaluator` inheriting the Orchestrator's model.
- **Lifecycle Safety Guard & Zero-Token Telemetry** (`hooks.json` + `scripts/hook_guard_and_telemetry.py`): Blocks destructive git commands, blinds workers from `.factory/holdouts/`, and logs bounded telemetry to `.factory/events.jsonl`.
- **Live n8n-Style Factory Monitor**: Bundled MCP App (`ui://factory/monitor.html`) for Antigravity's Side Pane & Sidebar plus a standalone web dashboard (`bin/factory-monitor-web.py`) on `http://127.0.0.1:4800`.

## Quick Start in Any Repository

1. Ask Antigravity: `Initialize the Software Factory for this repository` (uses the `factory-init` skill).
2. Ask Antigravity: `Open the Factory Monitor panel` (calls `open_factory_monitor`).
3. Or launch the standalone web monitor:
   ```bash
   python3 ~/.gemini/config/plugins/software-factory/bin/factory-monitor-web.py --workspace /path/to/repo
   ```
