"""Stdlib unittest suite for Software Factory v2.0 contracts, hooks, MCP server, UI, and hygiene."""

from __future__ import annotations

import ast
import importlib.util
import io
import json
import os
import py_compile
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from typing import Any
from unittest.mock import patch


PLUGIN_ROOT = Path(__file__).resolve().parent.parent
BIN_DIR = PLUGIN_ROOT / "bin"
SCRIPTS_DIR = PLUGIN_ROOT / "scripts"
UI_HTML = PLUGIN_ROOT / "ui" / "monitor.html"

if str(BIN_DIR) not in sys.path:
    sys.path.insert(0, str(BIN_DIR))
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import factory_snapshot  # noqa: E402
import hook_guard_and_telemetry  # noqa: E402


EXPECTED_11_NODES = (
    "orchestrator",
    "foundation",
    "worker_1",
    "worker_2",
    "worker_3",
    "staging_merge",
    "verifier",
    "tester",
    "evaluator",
    "merge_gate",
    "trunk_check",
)

# Constructed dynamically so this test file itself contains zero literal personal paths.
FORBIDDEN_PERSONAL_PATH_RE = re.compile(r"/" + r"(?:Users|home)/[A-Za-z0-9._-]+")


def _load_mcp_module():
    mcp_path = BIN_DIR / "factory-monitor-mcp.py"
    spec = importlib.util.spec_from_file_location("factory_monitor_mcp", mcp_path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class TestHookGuardAndTelemetry(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = Path(tempfile.mkdtemp(prefix="sf-hook-test-"))
        self.ws = self.tmpdir / "repo"
        (self.ws / ".factory").mkdir(parents=True)

    def tearDown(self) -> None:
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def _run_hook(
        self,
        payload: dict[str, Any],
        env_overrides: dict[str, str] | None = None,
    ) -> tuple[int, dict[str, Any]]:
        env = os.environ.copy()
        env.pop("FACTORY_ROLE", None)
        env.pop("FACTORY_NODE", None)
        env["HOME"] = str(self.tmpdir)
        if env_overrides:
            env.update(env_overrides)
        proc = subprocess.run(
            [sys.executable, str(SCRIPTS_DIR / "hook_guard_and_telemetry.py")],
            input=json.dumps(payload),
            text=True,
            capture_output=True,
            env=env,
            timeout=5,
        )
        self.assertEqual(proc.returncode, 0, f"Hook failed stderr={proc.stderr!r}")
        out = json.loads(proc.stdout.strip())
        return proc.returncode, out

    def test_pretool_blocks_force_push(self) -> None:
        for cmd in (
            "git push origin main --force",
            "git push -f origin factory/001-w1",
            "git -C /tmp/repo push --force origin main",
            'git -C "/tmp/my repo" push --force-with-lease origin main',
        ):
            _, out = self._run_hook(
                {
                    "hookEventName": "PreToolUse",
                    "cwd": str(self.ws),
                    "toolCall": {"name": "run_command", "args": {"CommandLine": cmd}},
                }
            )
            self.assertEqual(out.get("decision"), "deny", f"Expected force-push block for {cmd}")
            self.assertIn("force", out.get("reason", "").lower())

    def test_pretool_blocks_delete_main_and_git_c_variants(self) -> None:
        for cmd in ("git branch -D main", "git -C /tmp/repo branch -D main"):
            _, out = self._run_hook(
                {
                    "hookEventName": "PreToolUse",
                    "cwd": str(self.ws),
                    "toolCall": {"name": "run_command", "args": {"CommandLine": cmd}},
                }
            )
            self.assertEqual(out.get("decision"), "deny", f"Expected delete-main block for {cmd}")

    def test_pretool_blocks_reset_hard_main(self) -> None:
        for cmd in ("git reset --hard main", "git -C /tmp/repo reset --hard main"):
            _, out = self._run_hook(
                {
                    "hookEventName": "PreToolUse",
                    "cwd": str(self.ws),
                    "toolCall": {
                        "name": "run_command",
                        "args": {"CommandLine": cmd},
                    },
                }
            )
            self.assertEqual(out.get("decision"), "deny", f"Expected reset --hard block for {cmd}")
            self.assertIn("reset --hard", out.get("reason", "").lower())

        # Also block `git reset --hard` without argument when checked out on `main`
        git_dir = self.ws / ".git"
        git_dir.mkdir(exist_ok=True)
        (git_dir / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
        _, out_on_main = self._run_hook(
            {
                "hookEventName": "PreToolUse",
                "cwd": str(self.ws),
                "toolCall": {
                    "name": "run_command",
                    "args": {"CommandLine": "git reset --hard HEAD~1"},
                },
            }
        )
        self.assertEqual(out_on_main.get("decision"), "deny")

    def test_pretool_blocks_holdout_access_during_rework_phase(self) -> None:
        (self.ws / ".factory" / "state.json").write_text(
            json.dumps({"phase": "REWORK"}), encoding="utf-8"
        )
        _, out = self._run_hook(
            {
                "hookEventName": "PreToolUse",
                "cwd": str(self.ws),
                "toolCall": {
                    "name": "read_file",
                    "args": {"Path": str(self.ws / ".factory" / "holdouts" / "test_case.json")},
                },
            }
        )
        self.assertEqual(out.get("decision"), "deny")
        self.assertIn("holdout", out.get("reason", "").lower())

    def test_pretool_blocks_holdout_access_during_foundation_and_workers_phases(self) -> None:
        for phase in ("FOUNDATION", "WORKERS"):
            (self.ws / ".factory" / "state.json").write_text(
                json.dumps({"phase": phase}), encoding="utf-8"
            )
            _, out = self._run_hook(
                {
                    "hookEventName": "PreToolUse",
                    "cwd": str(self.ws),
                    "toolCall": {
                        "name": "read_file",
                        "args": {"Path": ".factory/holdouts/secret_eval.md"},
                    },
                }
            )
            self.assertEqual(
                out.get("decision"),
                "deny",
                f"Expected holdout access deny during phase={phase}",
            )
            self.assertIn("holdout", out.get("reason", "").lower())

    def test_pretool_allows_tester_holdout_access_during_verify_and_test(self) -> None:
        (self.ws / ".factory" / "state.json").write_text(
            json.dumps({"phase": "VERIFY_AND_TEST"}), encoding="utf-8"
        )
        _, out = self._run_hook(
            {
                "hookEventName": "PreToolUse",
                "cwd": str(self.ws),
                "toolCall": {
                    "name": "read_file",
                    "args": {"Path": str(self.ws / ".factory" / "holdouts" / "test_case.json")},
                },
            },
            env_overrides={"FACTORY_ROLE": "tester"},
        )
        self.assertEqual(out.get("decision"), "allow")

    def test_stop_hook_returns_allow_protojson(self) -> None:
        _, out = self._run_hook(
            {
                "hookEventName": "Stop",
                "cwd": str(self.ws),
                "terminationReason": "COMPLETE",
            }
        )
        self.assertEqual(out, {"decision": "allow"})

    def test_posttool_hook_returns_empty_object(self) -> None:
        _, out = self._run_hook(
            {
                "hookEventName": "PostToolUse",
                "cwd": str(self.ws),
                "toolCall": {"name": "read_file", "args": {"Path": "README.md"}},
            }
        )
        self.assertEqual(out, {})


class TestFactorySnapshotV2(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = Path(tempfile.mkdtemp(prefix="sf-snap-test-"))
        self.fake_home = self.tmpdir / "home"
        self.fake_home.mkdir(parents=True)
        self._home_patch = patch.dict(os.environ, {"HOME": str(self.fake_home)})
        self._home_patch.start()
        self.ws = self.tmpdir / "repo"
        (self.ws / ".factory").mkdir(parents=True)
        self.data_dir = self.tmpdir / "data"
        self.data_dir.mkdir(parents=True)

    def tearDown(self) -> None:
        self._home_patch.stop()
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def test_default_state_has_11_nodes(self) -> None:
        state = factory_snapshot.default_state("DemoRepo")
        nodes = state.get("nodes", {})
        for node_id in EXPECTED_11_NODES:
            self.assertIn(node_id, nodes, f"Missing v2 node in default_state: {node_id}")
        self.assertEqual(len(nodes), 11)

    def test_legacy_9_node_normalize_state_backfills_staging_merge_skipped_and_trunk_check(self) -> None:
        legacy_state = {
            "project": "LegacyRepo",
            "sprint_id": "001",
            "phase": "VERIFY_AND_TEST",
            "retry_count": 0,
            "max_retries": 2,
            "staging_branch": "factory/001-staging",
            "base_branch": "main",
            "nodes": {
                "orchestrator": {"status": "PASS"},
                "foundation": {"status": "PASS"},
                "worker_1": {"status": "PASS", "branch": "factory/001-w1-db"},
                "worker_2": {"status": "PASS", "branch": "factory/001-w2-ui"},
                "worker_3": {"status": "IDLE", "branch": "", "files_changed": []},
                "verifier": {"status": "LIVE"},
                "tester": {"status": "LIVE"},
                "evaluator": {"status": "IDLE"},
                "merge_gate": {"status": "IDLE"},
            },
        }
        (self.ws / ".factory" / "state.json").write_text(
            json.dumps(legacy_state, indent=2), encoding="utf-8"
        )
        snap = factory_snapshot.build_snapshot(self.data_dir, workspace_path=str(self.ws))
        nodes = snap["state"]["nodes"]
        for node_id in EXPECTED_11_NODES:
            self.assertIn(node_id, nodes, f"Legacy snapshot missing backfilled node: {node_id}")
        self.assertEqual(len(nodes), 11)
        self.assertEqual(nodes["staging_merge"]["status"], "PASS")
        self.assertEqual(nodes["staging_merge"]["branch"], "factory/001-staging")
        self.assertEqual(nodes["worker_3"]["status"], "SKIPPED")
        self.assertEqual(nodes["trunk_check"]["status"], "IDLE")

        # Verify POST_MERGE_REGRESSION -> trunk_check LIVE, and MERGED/DONE -> trunk_check PASS
        reg_state = factory_snapshot.normalize_state(
            {
                "phase": "POST_MERGE_REGRESSION",
                "nodes": {
                    "tester": {"status": "LIVE", "branch": "main", "checks": ["Smoke suite: PASS"]}
                },
            }
        )
        self.assertEqual(reg_state["nodes"]["trunk_check"]["status"], "LIVE")
        self.assertEqual(reg_state["nodes"]["tester"]["status"], "PASS")

        done_state = factory_snapshot.normalize_state({"phase": "MERGED", "nodes": {}})
        self.assertEqual(done_state["nodes"]["staging_merge"]["status"], "PASS")
        self.assertEqual(done_state["nodes"]["trunk_check"]["status"], "PASS")

    def test_check_write_set_glob_violation_detection(self) -> None:
        owned = ["ui/**", "app/src/main/java/**/core/model/*", "tests/test_software_factory.py"]
        res_ok = factory_snapshot.check_write_set(
            owned,
            [
                "ui/monitor.html",
                "ui/assets/icon.svg",
                "app/src/main/java/com/demo/core/model/Expense.kt",
                "tests/test_software_factory.py",
            ],
        )
        self.assertTrue(res_ok["ok"])
        self.assertEqual(res_ok["violations"], [])

        # Out-of-bounds edits MUST be detected even when owned_paths contains `**` globs!
        res_bad = factory_snapshot.check_write_set(
            owned,
            [
                "ui/monitor.html",
                "bin/factory_snapshot.py",
                "app/src/main/java/com/demo/core/db/AppDatabase.kt",
            ],
        )
        self.assertFalse(res_bad["ok"])
        self.assertEqual(
            res_bad["violations"],
            ["bin/factory_snapshot.py", "app/src/main/java/com/demo/core/db/AppDatabase.kt"],
        )

    def test_tech_debt_notes_auto_capture_into_backlog(self) -> None:
        # 1. Explicit tech_debt_notes parameter
        factory_snapshot.update_state_file(
            self.data_dir,
            str(self.ws),
            {
                "sprint_id": "002",
                "tech_debt_notes": ["Extract regex constants to companion object"],
            },
        )
        # 2. Evaluator non_blocking_notes auto-captured on DONE (plus duplicate deduplication)
        factory_snapshot.update_state_file(
            self.data_dir,
            str(self.ws),
            {
                "phase": "DONE",
                "nodes": {
                    "evaluator": {
                        "status": "PASS",
                        "non_blocking_notes": [
                            "Extract regex constants to companion object",
                            "Add retry jitter to SSE reconnect",
                        ],
                    }
                },
            },
        )
        backlog_path = self.ws / ".factory" / "backlog.json"
        self.assertTrue(backlog_path.is_file(), "Expected backlog.json to be created for tech debt")
        backlog = json.loads(backlog_path.read_text(encoding="utf-8"))
        stories = backlog.get("stories", [])
        self.assertEqual(len(stories), 2)
        self.assertEqual(stories[0]["id"], "TD-01")
        self.assertEqual(stories[0]["sprint_id"], "BACKLOG")
        self.assertEqual(stories[0]["status"], "BACKLOG")
        self.assertEqual(stories[0]["tag"], "Tech Debt")
        self.assertEqual(stories[0]["title"], "Extract regex constants to companion object")
        self.assertEqual(stories[1]["id"], "TD-02")
        self.assertEqual(stories[1]["title"], "Add retry jitter to SSE reconnect")

    def test_kanban_column_derivation(self) -> None:
        backlog_seed = {
            "sprints": [{"id": "001", "title": "Sprint 001"}],
            "stories": [
                {
                    "id": "S-01",
                    "sprint_id": "001",
                    "node": "worker_1",
                    "title": "Implement Encrypted DB",
                    "status": "SPRINT_READY",
                    "points": 5,
                },
                {
                    "id": "TD-01",
                    "sprint_id": "BACKLOG",
                    "node": "",
                    "title": "Future Cleanup",
                    "status": "BACKLOG",
                    "points": 1,
                },
            ],
        }
        (self.ws / ".factory" / "backlog.json").write_text(
            json.dumps(backlog_seed, indent=2), encoding="utf-8"
        )

        def col_for(patch_obj: dict[str, Any]) -> dict[str, Any]:
            (self.ws / ".factory" / "state.json").write_text(
                json.dumps({"sprint_id": "001", **patch_obj}), encoding="utf-8"
            )
            snap = factory_snapshot.build_snapshot(self.data_dir, workspace_path=str(self.ws))
            by_id = {st["id"]: st for st in snap["backlog"]["stories"]}
            self.assertEqual(by_id["TD-01"]["column"], "BACKLOG")
            return by_id["S-01"]

        self.assertEqual(col_for({"phase": "PLANNING"})["column"], "SPRINT_READY")

        live_story = col_for({"phase": "WORKERS", "nodes": {"worker_1": {"status": "LIVE"}}})
        self.assertEqual(live_story["column"], "IN_PROGRESS")
        self.assertTrue(live_story["live_active"])

        qa_story = col_for(
            {
                "phase": "VERIFY_AND_TEST",
                "nodes": {"worker_1": {"status": "PASS"}, "verifier": {"status": "LIVE"}},
            }
        )
        self.assertEqual(qa_story["column"], "QA_GATES")
        self.assertTrue(qa_story["live_active"])

        rev_story = col_for(
            {
                "phase": "EVALUATION",
                "nodes": {
                    "worker_1": {"status": "PASS"},
                    "verifier": {"status": "PASS"},
                    "tester": {"status": "PASS"},
                    "evaluator": {"status": "LIVE"},
                },
            }
        )
        self.assertEqual(rev_story["column"], "REVIEW")

        rework_story = col_for(
            {
                "phase": "REWORK",
                "retry_count": 1,
                "nodes": {"worker_1": {"status": "PASS"}, "evaluator": {"status": "FAIL"}},
            }
        )
        self.assertEqual(rework_story["column"], "IN_PROGRESS")
        self.assertTrue(rework_story["rework"])

        gate_story = col_for(
            {
                "phase": "READY_FOR_MERGE",
                "nodes": {"merge_gate": {"status": "READY"}},
            }
        )
        self.assertEqual(gate_story["column"], "MERGE_GATE")

        trunk_live_story = col_for(
            {
                "phase": "POST_MERGE_REGRESSION",
                "nodes": {"merge_gate": {"status": "PASS"}, "trunk_check": {"status": "LIVE"}},
            }
        )
        self.assertEqual(trunk_live_story["column"], "MERGE_GATE")
        self.assertTrue(trunk_live_story["live_active"])

        done_story = col_for(
            {
                "phase": "DONE",
                "nodes": {"merge_gate": {"status": "PASS"}, "trunk_check": {"status": "PASS"}},
            }
        )
        self.assertEqual(done_story["column"], "DONE")


class TestMcpServer(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = Path(tempfile.mkdtemp(prefix="sf-mcp-test-"))
        self.fake_home = self.tmpdir / "home"
        self.fake_home.mkdir(parents=True)
        self._home_patch = patch.dict(os.environ, {"HOME": str(self.fake_home)})
        self._home_patch.start()
        self.ws = self.tmpdir / "workspace"
        (self.ws / ".factory").mkdir(parents=True)
        self.data_dir = self.tmpdir / "data"
        self.data_dir.mkdir(parents=True)
        self.mod = _load_mcp_module()

    def tearDown(self) -> None:
        self._home_patch.stop()
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def _rpc(self, req: dict[str, Any]) -> dict[str, Any]:
        buf = io.StringIO()
        with redirect_stdout(buf):
            self.mod.handle_request(req, self.data_dir)
        raw = buf.getvalue().strip()
        self.assertTrue(raw, f"Empty MCP response for {req.get('method')}")
        return json.loads(raw)

    def test_initialize_tools_list_and_resources_roundtrip(self) -> None:
        init_res = self._rpc(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {"protocolVersion": "2025-03-26"},
            }
        )
        self.assertEqual(init_res["result"]["protocolVersion"], "2025-03-26")
        self.assertIn("tools", init_res["result"]["capabilities"])

        tools_res = self._rpc({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
        tool_names = {t["name"] for t in tools_res["result"]["tools"]}
        self.assertEqual(
            tool_names,
            {"open_factory_monitor", "get_factory_snapshot", "update_factory_state"},
        )

        res_list = self._rpc({"jsonrpc": "2.0", "id": 3, "method": "resources/list", "params": {}})
        uris = {r["uri"] for r in res_list["result"]["resources"]}
        self.assertIn(self.mod.APP_URI, uris)

        res_read = self._rpc(
            {
                "jsonrpc": "2.0",
                "id": 4,
                "method": "resources/read",
                "params": {"uri": self.mod.APP_URI},
            }
        )
        contents = res_read["result"]["contents"]
        self.assertEqual(len(contents), 1)
        self.assertEqual(contents[0]["mimeType"], "text/html;profile=mcp-app")
        self.assertIn("Software Factory", contents[0]["text"])

    def test_open_factory_monitor_and_update_factory_state_roundtrip(self) -> None:
        upd_res = self._rpc(
            {
                "jsonrpc": "2.0",
                "id": 10,
                "method": "tools/call",
                "params": {
                    "name": "update_factory_state",
                    "arguments": {
                        "workspace_path": str(self.ws),
                        "patch": {
                            "sprint_id": "007",
                            "phase": "INTEGRATION",
                            "nodes": {
                                "worker_1": {
                                    "status": "PASS",
                                    "branch": "factory/007-w1-core",
                                }
                            },
                            "tech_debt_notes": ["Document new MCP resource URI"],
                        },
                    },
                },
            }
        )
        self.assertFalse(upd_res["result"]["isError"])
        self.assertEqual(upd_res["result"]["structuredContent"]["sprint_id"], "007")
        self.assertEqual(upd_res["result"]["structuredContent"]["phase"], "INTEGRATION")

        open_res = self._rpc(
            {
                "jsonrpc": "2.0",
                "id": 11,
                "method": "tools/call",
                "params": {
                    "name": "open_factory_monitor",
                    "arguments": {"workspace_path": str(self.ws)},
                },
            }
        )
        self.assertFalse(open_res["result"]["isError"])
        snap = open_res["result"]["structuredContent"]
        self.assertEqual(Path(snap["workspace"]).resolve(), self.ws.resolve())
        self.assertEqual(snap["state"]["phase"], "INTEGRATION")
        self.assertEqual(snap["state"]["nodes"]["staging_merge"]["status"], "LIVE")
        self.assertEqual(snap["state"]["nodes"]["worker_2"]["status"], "SKIPPED")
        self.assertEqual(len(snap["backlog"]["stories"]), 1)
        self.assertEqual(snap["backlog"]["stories"][0]["id"], "TD-01")


class TestMonitorUiIntegrity(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.html = UI_HTML.read_text(encoding="utf-8")

    def test_all_11_nodes_titles_roles_and_7_kanban_columns_present(self) -> None:
        for node_id in EXPECTED_11_NODES:
            self.assertIn(f'id:"{node_id}"', self.html, f"Missing DAG node {node_id} in monitor.html")

        expected_labels = (
            "1. Spec & Slice Plan",
            "2. Shared Foundation",
            "3A. Feature Slice 1",
            "3B. Feature Slice 2",
            "3C. Feature Slice 3",
            "4. Staging Merge",
            "5A. Build, Lint & Security",
            "5B. Unit, Holdout & UI Tests",
            "6. Spec & Code Review",
            "7. Human Merge Gate",
            "8. Main Trunk Check",
        )
        for lbl in expected_labels:
            self.assertIn(lbl, self.html, f"Missing self-explanatory stage label: {lbl}")

        expected_kb_cols = (
            'label:"Backlog"',
            'label:"1\\u20132. Spec Ready"',
            'label:"3\\u20134. Building Slices"',
            'label:"5. Build & Tests"',
            'label:"6. Spec & Code Review"',
            'label:"7. Human Merge Gate"',
            'label:"8. Shipped (main)"',
        )
        for col in expected_kb_cols:
            self.assertIn(col, self.html, f"Missing aligned Kanban column header: {col}")

        self.assertIn('viewBox="0 0 1840 376"', self.html)
        self.assertIn("width: 1840px; height: 376px", self.html)
        self.assertIn('class="node-role"', self.html)
        self.assertIn('class="grid-4"', self.html)

    def test_skipped_styles_and_rework_loop_present(self) -> None:
        self.assertIn(".dag-node.st-skipped", self.html)
        self.assertIn(".status-pill.st-skipped", self.html)
        self.assertIn(".wire-skipped", self.html)
        self.assertIn("Rework Loop", self.html)
        self.assertIn('t==="SKIPPED"?"st-skipped"', self.html)

    def test_broken_glob_bug_removed_and_balanced_html_tags(self) -> None:
        self.assertNotIn('i.includes("**")', self.html)
        self.assertIn("function globMatches(", self.html)
        self.assertIn("function normalizeClientState(", self.html)
        self.assertIn("Send Merge Approval to Chat", self.html)
        self.assertIn("Copy Merge Command", self.html)
        self.assertIn("@modelcontextprotocol/client", self.html)

        self.assertEqual(self.html.count("<script>"), 1)
        self.assertEqual(self.html.count("</script>"), 1)
        self.assertEqual(len(re.findall(r"<html\b", self.html, re.IGNORECASE)), 1)
        self.assertEqual(len(re.findall(r"</html>", self.html, re.IGNORECASE)), 1)
        self.assertEqual(len(re.findall(r"<body\b", self.html, re.IGNORECASE)), 1)
        self.assertEqual(len(re.findall(r"</body>", self.html, re.IGNORECASE)), 1)

    def test_script_syntax_and_client_helpers_if_node_available(self) -> None:
        m = re.search(r"<script>(.*)</script>", self.html, re.DOTALL)
        self.assertIsNotNone(m)
        node_bin = shutil.which("node")
        if node_bin:
            assert m is not None
            script_body = m.group(1)
            proc = subprocess.run(
                [node_bin, "--check", "-"],
                input=script_body,
                text=True,
                capture_output=True,
                timeout=10,
            )
            self.assertEqual(proc.returncode, 0, f"monitor.html JS syntax error: {proc.stderr}")

            # Verify globMatches & normalizeClientState behavior directly in Node
            fn_start = script_body.index("var yd=[")
            fn_end = script_body.index("function renderKanban(")
            helper_slice = (
                "const pa = { object: () => ({ passthrough: () => ({}) }), boolean: () => ({ optional: () => ({}) }) };\n"
                + script_body[fn_start:fn_end]
                + """
const assert = require("assert");
assert.strictEqual(globMatches("ui/**", "ui/monitor.html"), true);
assert.strictEqual(globMatches("ui/**", "bin/factory_snapshot.py"), false);
assert.strictEqual(globMatches("app/**/core/model/*", "app/src/java/com/x/core/model/Foo.kt"), true);
assert.strictEqual(globMatches("app/**/core/model/*", "app/src/java/com/x/core/db/Foo.kt"), false);
assert.strictEqual(SE({owned_paths:["ui/**"], files_changed:["ui/monitor.html", "bin/x.py"]}).ok, false);
const norm = normalizeClientState({
  state: {
    phase: "VERIFY_AND_TEST",
    nodes: {
      orchestrator: {status: "PASS"},
      foundation: {status: "PASS"},
      worker_1: {status: "PASS", branch: "factory/001-w1"},
      worker_2: {status: "IDLE", branch: "", files_changed: []},
      verifier: {status: "LIVE"}
    }
  }
});
assert.strictEqual(norm.state.nodes.staging_merge.status, "PASS");
assert.strictEqual(norm.state.nodes.worker_2.status, "SKIPPED");
assert.strictEqual(norm.state.nodes.trunk_check.status, "IDLE");
"""
            )
            eval_proc = subprocess.run(
                [node_bin, "-e", helper_slice],
                text=True,
                capture_output=True,
                timeout=10,
            )
            self.assertEqual(
                eval_proc.returncode,
                0,
                f"Client helper assertions failed: {eval_proc.stderr}",
            )


class TestRepoHygiene(unittest.TestCase):
    def test_zero_personal_machine_paths_repo_wide(self) -> None:
        skip_dirs = {".git", "__pycache__", ".factory", "node_modules"}
        offenders: list[str] = []
        for path in PLUGIN_ROOT.rglob("*"):
            if any(part in skip_dirs for part in path.parts):
                continue
            if not path.is_file():
                continue
            if path.suffix in {".pyc", ".png", ".jpg", ".ico", ".woff2", ".zip"}:
                continue
            try:
                text = path.read_text(encoding="utf-8")
            except UnicodeDecodeError:
                continue
            for lineno, line in enumerate(text.splitlines(), 1):
                if FORBIDDEN_PERSONAL_PATH_RE.search(line):
                    offenders.append(f"{path.relative_to(PLUGIN_ROOT)}:{lineno}")
        self.assertEqual(offenders, [], f"Found hardcoded personal paths: {offenders}")

    def test_manifests_and_python_files_compile(self) -> None:
        plugin_meta = json.loads((PLUGIN_ROOT / "plugin.json").read_text(encoding="utf-8"))
        self.assertIn("name", plugin_meta)
        self.assertIn("version", plugin_meta)
        hooks_meta = json.loads((PLUGIN_ROOT / "hooks.json").read_text(encoding="utf-8"))
        self.assertIsInstance(hooks_meta, dict)

        with tempfile.TemporaryDirectory(prefix="sf-pyc-") as tmp_pyc_dir:
            for folder in ("bin", "scripts", "tests"):
                py_files = sorted((PLUGIN_ROOT / folder).glob("*.py"))
                self.assertTrue(py_files, f"Expected Python files in {folder}/")
                for idx, py_file in enumerate(py_files):
                    cfile = Path(tmp_pyc_dir) / f"{folder}_{idx}.pyc"
                    py_compile.compile(str(py_file), cfile=str(cfile), doraise=True)

        pipeline_path = PLUGIN_ROOT / "skills" / "factory-sprint" / "scripts" / "factory_pipeline.py"
        self.assertTrue(pipeline_path.is_file(), "Missing skills/factory-sprint/scripts/factory_pipeline.py")
        pipeline_src = pipeline_path.read_text(encoding="utf-8")
        compile(pipeline_src, str(pipeline_path), "exec", flags=ast.PyCF_ALLOW_TOP_LEVEL_AWAIT)
        self.assertIn("await run_pipeline()", pipeline_src)

    def test_pipeline_tech_debt_schema_parity(self) -> None:
        pipeline_path = PLUGIN_ROOT / "skills" / "factory-sprint" / "scripts" / "factory_pipeline.py"
        src = pipeline_path.read_text(encoding="utf-8")
        # Strip top-level await block so helper functions can be unit-tested directly
        exec_src = src.replace('if "WORKSPACES" in globals():\n    await run_pipeline()', "")
        with tempfile.TemporaryDirectory(prefix="sf-pipe-td-") as td:
            repo_dir = Path(td)
            ns: dict[str, Any] = {"WORKSPACES": [str(repo_dir)], "__name__": "factory_pipeline_test"}
            exec(compile(exec_src, str(pipeline_path), "exec"), ns)
            ns["_record_tech_debt_notes"](["Unify retry backoff helper"], "009")
            backlog = json.loads((repo_dir / ".factory" / "backlog.json").read_text(encoding="utf-8"))
            self.assertEqual(len(backlog["stories"]), 1)
            story = backlog["stories"][0]
            self.assertEqual(
                story,
                {
                    "id": "TD-01",
                    "sprint_id": "BACKLOG",
                    "node": "",
                    "title": "Unify retry backoff helper",
                    "description": "Auto-captured Evaluator non-blocking note from Sprint 009.",
                    "status": "BACKLOG",
                    "tag": "Tech Debt",
                    "points": 1,
                    "acceptance_criteria": ["Unify retry backoff helper"],
                },
            )


HAS_USAGE_BACKEND = all(
    hasattr(factory_snapshot, fn)
    for fn in ("parse_transcript", "resolve_children", "build_usage", "write_token_ledger")
)
HAS_HOOK_USAGE_REGISTRY = "usage_sessions.json" in (
    SCRIPTS_DIR / "hook_guard_and_telemetry.py"
).read_text(encoding="utf-8")
HAS_UI_USAGE = "usage-hud" in UI_HTML.read_text(encoding="utf-8")

EXPECTED_USAGE_LENSES = ("stage", "agent", "activity", "story", "sprint")
EXPECTED_USAGE_LENS_LABELS = ("By Stage", "By Agent", "By Activity", "By Story", "By Sprint")
EXPECTED_USAGE_CHARTS = (
    "rework-waterfall",
    "burn-timeline",
    "cache-efficiency",
    "cost-scatter",
    "context-curve",
    "io-ratio",
    "quota-burndown",
    "failed-agent-cost",
    "gate-efficiency",
    "retry-heat",
    "tool-cost",
    "orchestrator-share",
)
FORBIDDEN_USERS_SEGMENT = "/" + "Users/"
FORBIDDEN_HOME_SEGMENT = "/" + "home/"


def _write_jsonl(path: Path, rows: list[dict[str, Any] | str], mtime_offset_s: int = 3600) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = [r if isinstance(r, str) else json.dumps(r) for r in rows]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    old_ts = time.time() - mtime_offset_s
    os.utime(path, (old_ts, old_ts))
    return path


def _planner_step(
    step_index: int,
    created_at: str,
    model: str,
    input_tokens: int,
    cache_read_tokens: int,
    output_tokens: int,
    tool_calls: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    return {
        "type": "PLANNER_RESPONSE",
        "step_index": step_index,
        "created_at": created_at,
        "model": model,
        "input_tokens": input_tokens,
        "cache_read_tokens": cache_read_tokens,
        "output_tokens": output_tokens,
        "tool_calls": tool_calls or [],
    }


def _spawn_result_step(step_index: int, created_at: str, conv_id: str, transcript: Path) -> dict[str, Any]:
    return {
        "type": "TOOL_RESPONSE",
        "step_index": step_index,
        "created_at": created_at,
        "content": json.dumps(
            {
                "conversationId": conv_id,
                "logAbsoluteUri": transcript.as_uri(),
            }
        ),
    }


def _build_fixture_workspace(root: Path) -> dict[str, Any]:
    """Create synthetic parent/child/nested/failed/resumed/rework transcripts + backlog."""
    ws = root / "repo"
    fac = ws / ".factory"
    fac.mkdir(parents=True, exist_ok=True)
    tx_dir = root / "transcripts"

    # Child transcripts
    t_nested = _write_jsonl(
        tx_dir / "conv-nested" / "transcript.jsonl",
        [
            _planner_step(1, "2026-12-22T09:01:10Z", "gemini-4-hydrogen-medium", 350, 50, 90),
        ],
    )
    t_w1 = _write_jsonl(
        tx_dir / "conv-w1" / "transcript.jsonl",
        [
            _planner_step(
                1,
                "2026-12-22T09:01:00Z",
                "gemini-4-hydrogen-high",
                400,
                100,
                120,
                [{"name": "read_file", "args": {"Path": "src/a.py"}}],
            ),
            _planner_step(
                2,
                "2026-12-22T09:01:05Z",
                "gemini-4-hydrogen-high",
                1200,
                400,
                200,
                [
                    {
                        "name": "invoke_subagent",
                        "args": {
                            "TypeName": "factory-worker",
                            "Role": "Worker 1 Helper",
                            "Model": "Gemini Hydrogen (Medium)",
                        },
                    }
                ],
            ),
            _spawn_result_step(3, "2026-12-22T09:01:06Z", "conv-nested", t_nested),
            _planner_step(4, "2026-12-22T09:01:30Z", "gemini-4-hydrogen-high", 300, 1500, 180),
        ],
    )
    t_w2 = _write_jsonl(
        tx_dir / "conv-w2" / "transcript.jsonl",
        [
            _planner_step(
                1,
                "2026-12-22T09:02:00Z",
                "gemini-4-hydrogen-high",
                800,
                200,
                300,
                [{"name": "edit_file", "args": {"Path": "src/b.py"}}],
            ),
            _planner_step(2, "2026-12-22T09:02:20Z", "gemini-4-hydrogen-high", 450, 900, 250),
        ],
    )
    t_w3 = _write_jsonl(
        tx_dir / "conv-w3" / "transcript.jsonl",
        [
            _planner_step(1, "2026-12-22T09:03:00Z", "gemini-4-hydrogen-high", 700, 0, 150),
            {
                "type": "ERROR",
                "step_index": 2,
                "created_at": "2026-12-22T09:03:05Z",
                "status": "RESOURCE_EXHAUSTED",
                "error": "RESOURCE_EXHAUSTED: quota exceeded for tier",
                "content": "RESOURCE_EXHAUSTED",
            },
        ],
    )
    t_rework = _write_jsonl(
        tx_dir / "conv-rework" / "transcript.jsonl",
        [
            _planner_step(1, "2026-12-22T09:05:00Z", "gemini-4-hydrogen-high", 600, 300, 220),
        ],
    )
    t_ver = _write_jsonl(
        tx_dir / "conv-ver" / "transcript.jsonl",
        [
            _planner_step(1, "2026-12-22T09:06:00Z", "gemini-4-hydrogen-medium", 400, 600, 80),
        ],
    )
    t_tst = _write_jsonl(
        tx_dir / "conv-tst" / "transcript.jsonl",
        [
            _planner_step(1, "2026-12-22T09:06:10Z", "gemini-4-hydrogen-high", 500, 700, 110),
        ],
    )
    t_eval = _write_jsonl(
        tx_dir / "conv-eval" / "transcript.jsonl",
        [
            _planner_step(1, "2026-12-22T09:07:00Z", "gemini-4-carbon-medium", 900, 1000, 140),
        ],
    )

    # Orchestrator parent transcript invoking all children + send_message to conv-w1
    t_orch = _write_jsonl(
        tx_dir / "conv-orch" / "transcript.jsonl",
        [
            _planner_step(
                1,
                "2026-12-22T09:00:00Z",
                "gemini-4-carbon-high",
                500,
                0,
                100,
                [{"name": "invoke_subagent", "args": {"TypeName": "factory-worker", "Role": "Worker 1", "Model": "Gemini Hydrogen (High)"}}],
            ),
            _spawn_result_step(2, "2026-12-22T09:00:01Z", "conv-w1", t_w1),
            _planner_step(
                3,
                "2026-12-22T09:00:10Z",
                "gemini-4-carbon-high",
                600,
                400,
                150,
                [{"name": "invoke_subagent", "args": {"TypeName": "factory-worker", "Role": "Worker 2", "Model": "Gemini Hydrogen (High)"}}],
            ),
            _spawn_result_step(4, "2026-12-22T09:00:11Z", "conv-w2", t_w2),
            _planner_step(
                5,
                "2026-12-22T09:00:20Z",
                "gemini-4-carbon-high",
                300,
                900,
                80,
                [{"name": "invoke_subagent", "args": {"TypeName": "factory-worker", "Role": "Worker 3", "Model": "Gemini Hydrogen (High)"}}],
            ),
            _spawn_result_step(6, "2026-12-22T09:00:21Z", "conv-w3", t_w3),
            _planner_step(
                7,
                "2026-12-22T09:04:50Z",
                "gemini-4-carbon-high",
                200,
                1000,
                70,
                [{"name": "invoke_subagent", "args": {"TypeName": "factory-worker", "Role": "Worker 2 Rework", "Model": "Gemini Hydrogen (High)"}}],
            ),
            _spawn_result_step(8, "2026-12-22T09:04:51Z", "conv-rework", t_rework),
            _planner_step(
                9,
                "2026-12-22T09:05:50Z",
                "gemini-4-carbon-high",
                250,
                1100,
                60,
                [{"name": "invoke_subagent", "args": {"TypeName": "factory-verifier", "Role": "Verifier", "Model": "Gemini Hydrogen (Medium)"}}],
            ),
            _spawn_result_step(10, "2026-12-22T09:05:51Z", "conv-ver", t_ver),
            _planner_step(
                11,
                "2026-12-22T09:05:55Z",
                "gemini-4-carbon-high",
                220,
                1200,
                55,
                [{"name": "invoke_subagent", "args": {"TypeName": "factory-tester", "Role": "Tester", "Model": "Gemini Hydrogen (High)"}}],
            ),
            _spawn_result_step(12, "2026-12-22T09:05:56Z", "conv-tst", t_tst),
            _planner_step(
                13,
                "2026-12-22T09:06:50Z",
                "gemini-4-carbon-high",
                210,
                1300,
                45,
                [{"name": "invoke_subagent", "args": {"TypeName": "factory-evaluator", "Role": "Evaluator", "Model": "Gemini Carbon (Medium)"}}],
            ),
            _spawn_result_step(14, "2026-12-22T09:06:51Z", "conv-eval", t_eval),
            _planner_step(
                15,
                "2026-12-22T09:07:30Z",
                "gemini-4-carbon-high",
                180,
                1400,
                40,
                [{"name": "send_message", "args": {"Recipient": "conv-w1", "Message": "Rework [w1]: handle empty list"}}],
            ),
            _planner_step(16, "2026-12-22T09:08:00Z", "gemini-4-carbon-high", 100, 1500, 33),
        ],
    )

    state = factory_snapshot.default_state("TokenFixture")
    state["sprint_id"] = "003"
    state["phase"] = "EVALUATION"
    state["retry_count"] = 1
    state["nodes"]["verifier"]["checks"] = ["Lint failed: unused import"]
    state["nodes"]["evaluator"]["blocking_issues"] = ["[w2] missing boundary check"]
    (fac / "state.json").write_text(json.dumps(state, indent=2), encoding="utf-8")

    backlog = {
        "sprints": [
            {"id": "002", "title": "Sprint 002"},
            {"id": "003", "title": "Sprint 003"},
        ],
        "stories": [
            {
                "id": "S-01",
                "sprint_id": "003",
                "node": "worker_1",
                "title": "Slice 1",
                "status": "IN_PROGRESS",
                "points": 1,
            },
            {
                "id": "S-02",
                "sprint_id": "003",
                "node": "worker_2",
                "title": "Slice 2",
                "status": "IN_PROGRESS",
                "points": 2,
            },
            {
                "id": "S-03",
                "sprint_id": "003",
                "node": "worker_3",
                "title": "Slice 3",
                "status": "IN_PROGRESS",
                "points": 4,
            },
        ],
    }
    (fac / "backlog.json").write_text(json.dumps(backlog, indent=2), encoding="utf-8")

    ledger = {
        "sprints": [
            {
                "sprint_id": "002",
                "title": "Sprint 002",
                "dev": 4000,
                "test": 800,
                "verify": 500,
                "review": 700,
                "orchestration": 1200,
                "fresh_burn": 7200,
                "total_context": 18000,
                "story_points": 6,
                "tokens_per_point": 1200,
                "rework_tokens": 400,
            }
        ]
    }
    (fac / "token_ledger.json").write_text(json.dumps(ledger, indent=2), encoding="utf-8")

    registry = {
        "conv-orch": {
            "transcript_path": str(t_orch),
            "model": "gemini-4-carbon-high",
            "sprint_id": "003",
            "phase": "PLANNING",
            "retry_count": 0,
            "node": "orchestrator",
            "branch": "main",
            "first_seen": "2026-12-22T09:00:00Z",
            "last_seen": "2026-12-22T09:08:00Z",
        },
        "conv-w1": {
            "transcript_path": str(t_w1),
            "model": "gemini-4-hydrogen-high",
            "sprint_id": "003",
            "phase": "WORKERS",
            "retry_count": 0,
            "node": "worker_1",
            "branch": "factory/003-w1",
            "first_seen": "2026-12-22T09:01:00Z",
            "last_seen": "2026-12-22T09:01:30Z",
        },
        "conv-w2": {
            "transcript_path": str(t_w2),
            "model": "gemini-4-hydrogen-high",
            "sprint_id": "003",
            "phase": "WORKERS",
            "retry_count": 0,
            "node": "worker_2",
            "branch": "factory/003-w2",
            "first_seen": "2026-12-22T09:02:00Z",
            "last_seen": "2026-12-22T09:02:20Z",
        },
        "conv-w3": {
            "transcript_path": str(t_w3),
            "model": "gemini-4-hydrogen-high",
            "sprint_id": "003",
            "phase": "WORKERS",
            "retry_count": 0,
            "node": "worker_3",
            "branch": "factory/003-w3",
            "first_seen": "2026-12-22T09:03:00Z",
            "last_seen": "2026-12-22T09:03:05Z",
        },
        "conv-rework": {
            "transcript_path": str(t_rework),
            "model": "gemini-4-hydrogen-high",
            "sprint_id": "003",
            "phase": "REWORK",
            "retry_count": 1,
            "node": "worker_2",
            "branch": "factory/003-w2",
            "first_seen": "2026-12-22T09:05:00Z",
            "last_seen": "2026-12-22T09:05:10Z",
        },
        "conv-ver": {
            "transcript_path": str(t_ver),
            "model": "gemini-4-hydrogen-medium",
            "sprint_id": "003",
            "phase": "VERIFY_AND_TEST",
            "retry_count": 0,
            "node": "verifier",
            "branch": "factory/003-staging",
            "first_seen": "2026-12-22T09:06:00Z",
            "last_seen": "2026-12-22T09:06:05Z",
        },
        "conv-tst": {
            "transcript_path": str(t_tst),
            "model": "gemini-4-hydrogen-high",
            "sprint_id": "003",
            "phase": "VERIFY_AND_TEST",
            "retry_count": 0,
            "node": "tester",
            "branch": "factory/003-staging",
            "first_seen": "2026-12-22T09:06:10Z",
            "last_seen": "2026-12-22T09:06:15Z",
        },
        "conv-eval": {
            "transcript_path": str(t_eval),
            "model": "gemini-4-carbon-medium",
            "sprint_id": "003",
            "phase": "EVALUATION",
            "retry_count": 0,
            "node": "evaluator",
            "branch": "factory/003-staging",
            "first_seen": "2026-12-22T09:07:00Z",
            "last_seen": "2026-12-22T09:07:10Z",
        },
    }
    (fac / "usage_sessions.json").write_text(json.dumps(registry, indent=2), encoding="utf-8")

    return {
        "ws": ws,
        "state": state,
        "backlog": backlog,
        "transcripts": {
            "conv-orch": t_orch,
            "conv-w1": t_w1,
            "conv-nested": t_nested,
            "conv-w2": t_w2,
            "conv-w3": t_w3,
            "conv-rework": t_rework,
            "conv-ver": t_ver,
            "conv-tst": t_tst,
            "conv-eval": t_eval,
        },
        "expected": {
            "fresh_input": 9160,
            "cache_read": 14550,
            "output": 2473,
            "fresh_burn": 11633,
            "total_context": 26183,
            "cache_hit_pct": round(100 * 14550 / (9160 + 14550), 1),
            "rework_tokens": 820,
            "shared_fresh": 5323,
            "story_alloc": {"S-01": 760, "S-02": 1520, "S-03": 3043},
            "story_direct": {"S-01": 2840, "S-02": 2620, "S-03": 850},
        },
    }


@unittest.skipUnless(HAS_USAGE_BACKEND, "w1 token usage backend not yet merged")
class TestTokenUsageBackend(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = Path(tempfile.mkdtemp(prefix="sf-usage-test-"))
        self.fake_home = self.tmpdir / "home"
        self.fake_home.mkdir(parents=True)
        self._home_patch = patch.dict(os.environ, {"HOME": str(self.fake_home)})
        self._home_patch.start()
        self.data_dir = self.tmpdir / "data"
        self.data_dir.mkdir(parents=True)

    def tearDown(self) -> None:
        self._home_patch.stop()
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def test_parse_transcript_tolerates_malformed_lines_and_caches(self) -> None:
        tx = _write_jsonl(
            self.tmpdir / "parse.jsonl",
            [
                "{not valid json",
                {"type": "PLANNER_RESPONSE", "step_index": 1, "model": "gemini-4-hydrogen-high", "input_tokens": 100, "output_tokens": 25},
                {"type": "USER_MESSAGE", "content": "ignored"},
            ],
        )
        first = factory_snapshot.parse_transcript(tx)
        second = factory_snapshot.parse_transcript(tx)
        self.assertEqual(first, second)

        # Appending a new line must invalidate the (path, mtime_ns, size) cache.
        time.sleep(0.01)
        with tx.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(_planner_step(2, "2026-12-22T10:00:00Z", "gemini-4-hydrogen-high", 200, 50, 40)) + "\n")
        third = factory_snapshot.parse_transcript(tx)
        self.assertNotEqual(first, third)

    def test_resolve_children_handles_recursion_and_cycles(self) -> None:
        a = self.tmpdir / "cycle_a.jsonl"
        b = self.tmpdir / "cycle_b.jsonl"
        _write_jsonl(
            a,
            [
                _planner_step(1, "2026-12-22T09:00:00Z", "gemini-4-carbon-high", 10, 0, 5,
                              [{"name": "invoke_subagent", "args": {"TypeName": "factory-worker", "Role": "B", "Model": "Gemini Hydrogen (High)"}}]),
                _spawn_result_step(2, "2026-12-22T09:00:01Z", "conv-b", b),
            ],
        )
        _write_jsonl(
            b,
            [
                _planner_step(1, "2026-12-22T09:00:02Z", "gemini-4-hydrogen-high", 10, 0, 5,
                              [{"name": "invoke_subagent", "args": {"TypeName": "factory-worker", "Role": "A", "Model": "Gemini Carbon (High)"}}]),
                _spawn_result_step(2, "2026-12-22T09:00:03Z", "conv-a", a),
            ],
        )
        # Must terminate cleanly without RecursionError.
        children = factory_snapshot.resolve_children(a)
        self.assertTrue(children)

    def test_usage_unavailable_when_empty_or_corrupt(self) -> None:
        ws = self.tmpdir / "empty_repo"
        (ws / ".factory").mkdir(parents=True)
        snap = factory_snapshot.build_snapshot(self.data_dir, workspace_path=str(ws))
        self.assertIn("usage", snap)
        self.assertFalse(snap["usage"]["available"])

        (ws / ".factory" / "usage_sessions.json").write_text("{corrupt", encoding="utf-8")
        snap_corrupt = factory_snapshot.build_snapshot(self.data_dir, workspace_path=str(ws))
        self.assertIn("usage", snap_corrupt)
        self.assertFalse(snap_corrupt["usage"]["available"])

    def test_usage_contract_sums_attribution_allocation_statuses_and_privacy(self) -> None:
        fx = _build_fixture_workspace(self.tmpdir)
        ws = fx["ws"]
        exp = fx["expected"]

        snap = factory_snapshot.build_snapshot(self.data_dir, workspace_path=str(ws))
        self.assertIn("usage", snap)
        usage = snap["usage"]
        for key in (
            "available",
            "sprint_id",
            "totals",
            "by_stage",
            "by_agent",
            "by_model",
            "by_activity",
            "by_attempt",
            "by_story",
            "by_sprint",
            "by_tool",
            "timeline",
            "turns_by_session",
            "gates",
            "model_windows",
        ):
            self.assertIn(key, usage, f"Missing usage key: {key}")

        self.assertTrue(usage["available"])
        self.assertEqual(usage["sprint_id"], "003")

        totals = usage["totals"]
        self.assertEqual(totals["fresh_input"], exp["fresh_input"])
        self.assertEqual(totals["cache_read"], exp["cache_read"])
        self.assertEqual(totals["output"], exp["output"])
        self.assertEqual(totals["fresh_burn"], exp["fresh_burn"])
        self.assertEqual(totals["total_context"], exp["total_context"])
        self.assertEqual(totals["cache_hit_pct"], exp["cache_hit_pct"])
        self.assertEqual(totals["rework_tokens"], exp["rework_tokens"])
        self.assertEqual(totals["story_points"], 7)
        self.assertIsInstance(totals["tokens_per_point"], int)
        self.assertLessEqual(abs(totals["tokens_per_point"] - exp["fresh_burn"] / 7), 1)
        self.assertAlmostEqual(
            totals["rework_pct"],
            round(100 * exp["rework_tokens"] / exp["fresh_burn"], 1),
            places=1,
        )

        # Sum identities across every aggregation dimension (fresh_burn & total_context)
        for dim in ("by_agent", "by_stage", "by_activity", "by_model", "by_attempt"):
            rows = usage[dim]
            self.assertTrue(rows, f"Expected non-empty {dim}")
            self.assertEqual(
                sum(r["fresh_burn"] for r in rows),
                totals["fresh_burn"],
                f"{dim} fresh_burn sum mismatch",
            )
            self.assertEqual(
                sum(r["total_context"] for r in rows),
                totals["total_context"],
                f"{dim} total_context sum mismatch",
            )
            for row in rows:
                self.assertEqual(row["fresh_burn"], row["fresh_input"] + row["output"])
                self.assertEqual(
                    row["total_context"],
                    row["fresh_input"] + row["cache_read"] + row["output"],
                )
                denom = row["fresh_input"] + row["cache_read"]
                expected_hit = round(100 * row["cache_read"] / denom, 1) if denom else 0.0
                self.assertEqual(row["cache_hit_pct"], expected_hit)

        # by_agent sorting, Orchestrator, nested spawn, FAILED, RESUMED, DONE, attempt=2
        by_agent = usage["by_agent"]
        self.assertEqual(
            [a["fresh_burn"] for a in by_agent],
            sorted([a["fresh_burn"] for a in by_agent], reverse=True),
        )
        agents = {a["session_id"]: a for a in by_agent}
        for sid in ("conv-orch", "conv-w1", "conv-nested", "conv-w2", "conv-w3", "conv-rework", "conv-ver", "conv-tst", "conv-eval"):
            self.assertIn(sid, agents, f"Missing agent session: {sid}")
        self.assertTrue(agents["conv-orch"]["is_orchestrator"])
        self.assertEqual(agents["conv-orch"]["role"], "Orchestrator")
        self.assertEqual(agents["conv-orch"]["node"], "orchestrator")
        self.assertEqual(agents["conv-orch"]["model"], "Carbon (High)")
        self.assertEqual(agents["conv-eval"]["model"], "Carbon (Medium)")
        self.assertEqual(agents["conv-ver"]["model"], "Hydrogen (Medium)")
        self.assertEqual(agents["conv-w1"]["model"], "Hydrogen (High)")
        self.assertEqual(agents["conv-w1"]["status"], "RESUMED")
        self.assertEqual(agents["conv-w2"]["status"], "DONE")
        self.assertEqual(agents["conv-w3"]["status"], "FAILED")
        self.assertEqual(agents["conv-w3"]["fresh_burn"], 850)
        self.assertEqual(agents["conv-rework"]["attempt"], 2)
        self.assertEqual(agents["conv-nested"]["activity"], "Dev")

        # DAG ordering for by_stage and full 5-activity coverage
        stage_nodes = [s["node"] for s in usage["by_stage"]]
        order_idx = [EXPECTED_11_NODES.index(n) for n in stage_nodes]
        self.assertEqual(order_idx, sorted(order_idx))
        self.assertEqual(
            {a["activity"] for a in usage["by_activity"]},
            {"Dev", "Test", "Verify", "Review", "Orchestration"},
        )

        # Story allocation exactness with non-zero remainder -> largest-points story
        self.assertNotEqual(exp["shared_fresh"] % 7, 0)
        stories = {s["story_id"]: s for s in usage["by_story"]}
        self.assertEqual(set(stories), {"S-01", "S-02", "S-03"})
        self.assertEqual(sum(s["direct"] + s["allocated"] for s in usage["by_story"]), totals["fresh_burn"])
        self.assertEqual(sum(s["total"] for s in usage["by_story"]), totals["fresh_burn"])
        for sid, s in stories.items():
            self.assertEqual(s["direct"] + s["allocated"], s["total"])
            self.assertEqual(s["direct"], exp["story_direct"][sid])
            self.assertEqual(s["allocated"], exp["story_alloc"][sid])

        # History + live sprint in by_sprint
        sprint_ids = [sp["sprint_id"] for sp in usage["by_sprint"]]
        self.assertIn("002", sprint_ids)
        self.assertIn("003", sprint_ids)

        # Tool attribution (turn 1 read_file -> turn 2 input_tokens=1200)
        tools = {t["tool"]: t for t in usage["by_tool"]}
        self.assertIn("read_file", tools)
        self.assertGreaterEqual(tools["read_file"]["fresh_input"], 1200)

        # Timeline monotonic and ends at totals
        timeline = usage["timeline"]
        self.assertTrue(timeline)
        self.assertEqual(timeline[-1]["cumulative_fresh"], totals["fresh_burn"])
        self.assertEqual(timeline[-1]["cumulative_total"], totals["total_context"])
        for prev, curr in zip(timeline, timeline[1:]):
            self.assertLessEqual(prev["cumulative_fresh"], curr["cumulative_fresh"])
            self.assertLessEqual(prev["cumulative_total"], curr["cumulative_total"])

        # Turns, gates, and model_windows
        self.assertIn("conv-w1", usage["turns_by_session"])
        self.assertEqual({g["node"] for g in usage["gates"]}, {"verifier", "tester", "evaluator"})
        gates = {g["node"]: g for g in usage["gates"]}
        self.assertEqual(gates["verifier"]["fresh_burn"], 480)
        self.assertEqual(gates["tester"]["fresh_burn"], 610)
        self.assertEqual(gates["evaluator"]["fresh_burn"], 1040)
        for gate in gates.values():
            self.assertIsInstance(gate["defects_caught"], int)
            self.assertGreaterEqual(gate["defects_caught"], 0)
        self.assertTrue(usage["model_windows"])
        self.assertTrue(all(isinstance(v, int) and v > 0 for v in usage["model_windows"].values()))

        # Privacy: snapshot usage and token ledger contain no paths or transcript_path
        usage_json = json.dumps(usage)
        for forbidden in (FORBIDDEN_USERS_SEGMENT, FORBIDDEN_HOME_SEGMENT, "transcript_path", "transcriptPath", "logAbsoluteUri", "file://"):
            self.assertNotIn(forbidden, usage_json)
        for tx_path in fx["transcripts"].values():
            self.assertNotIn(str(tx_path), usage_json)

        factory_snapshot.write_token_ledger(ws, usage)
        ledger_path = ws / ".factory" / "token_ledger.json"
        self.assertTrue(ledger_path.is_file())
        ledger_text = ledger_path.read_text(encoding="utf-8")
        for forbidden in (FORBIDDEN_USERS_SEGMENT, FORBIDDEN_HOME_SEGMENT, "transcript_path", "transcriptPath", "logAbsoluteUri", "file://"):
            self.assertNotIn(forbidden, ledger_text)
        for tx_path in fx["transcripts"].values():
            self.assertNotIn(str(tx_path), ledger_text)
        self.assertIn('"003"', ledger_text)

    def test_zero_points_story_allocation_splits_equally_with_exact_sum(self) -> None:
        fx = _build_fixture_workspace(self.tmpdir)
        ws = fx["ws"]
        backlog = json.loads((ws / ".factory" / "backlog.json").read_text(encoding="utf-8"))
        for st in backlog["stories"]:
            st["points"] = 0
        (ws / ".factory" / "backlog.json").write_text(json.dumps(backlog), encoding="utf-8")
        usage = factory_snapshot.build_usage(ws, fx["state"], backlog)
        self.assertTrue(usage["available"])
        self.assertEqual(
            sum(s["direct"] + s["allocated"] for s in usage["by_story"]),
            usage["totals"]["fresh_burn"],
        )
        allocs = sorted(s["allocated"] for s in usage["by_story"])
        self.assertLessEqual(allocs[-1] - allocs[0], len(allocs) - 1)

    def test_zero_input_and_cache_turn_yields_zero_cache_hit_pct(self) -> None:
        ws = self.tmpdir / "zero_repo"
        fac = ws / ".factory"
        fac.mkdir(parents=True)
        tx = _write_jsonl(
            self.tmpdir / "zero_tx" / "transcript.jsonl",
            [_planner_step(1, "2026-12-22T09:00:00Z", "gemini-4-hydrogen-high", 0, 0, 42)],
        )
        state = factory_snapshot.default_state("ZeroTokenRepo")
        state["sprint_id"] = "004"
        (fac / "state.json").write_text(json.dumps(state), encoding="utf-8")
        (fac / "usage_sessions.json").write_text(
            json.dumps(
                {
                    "conv-zero": {
                        "transcript_path": str(tx),
                        "model": "gemini-4-hydrogen-high",
                        "sprint_id": "004",
                        "phase": "WORKERS",
                        "retry_count": 0,
                        "node": "worker_1",
                        "branch": "factory/004-w1",
                        "first_seen": "2026-12-22T09:00:00Z",
                        "last_seen": "2026-12-22T09:00:05Z",
                    }
                }
            ),
            encoding="utf-8",
        )
        usage = factory_snapshot.build_usage(ws, state, {"sprints": [], "stories": []})
        self.assertTrue(usage["available"])
        self.assertEqual(usage["totals"]["cache_hit_pct"], 0.0)
        self.assertEqual(usage["totals"]["fresh_burn"], 42)
        self.assertEqual(usage["totals"]["total_context"], 42)

    def test_done_transition_writes_sanitized_token_ledger(self) -> None:
        fx = _build_fixture_workspace(self.tmpdir)
        ws = fx["ws"]
        ledger_path = ws / ".factory" / "token_ledger.json"
        ledger_path.unlink(missing_ok=True)
        factory_snapshot.update_state_file(
            self.data_dir,
            str(ws),
            {"phase": "DONE", "nodes": {"trunk_check": {"status": "PASS"}}},
        )
        self.assertTrue(ledger_path.is_file())
        ledger_text = ledger_path.read_text(encoding="utf-8")
        self.assertNotIn(FORBIDDEN_USERS_SEGMENT, ledger_text)
        self.assertNotIn("transcript_path", ledger_text)
        self.assertIn('"003"', ledger_text)

    def test_mcp_server_version_2_1_0(self) -> None:
        mod = _load_mcp_module()
        buf = io.StringIO()
        with redirect_stdout(buf):
            mod.handle_request(
                {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-03-26"}},
                self.data_dir,
            )
        res = json.loads(buf.getvalue().strip())
        self.assertEqual(res["result"]["serverInfo"]["version"], "2.1.0")


@unittest.skipUnless(HAS_HOOK_USAGE_REGISTRY, "w1 hook usage registry not yet merged")
class TestHookUsageRegistry(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = Path(tempfile.mkdtemp(prefix="sf-hook-reg-"))
        self.ws = self.tmpdir / "repo"
        (self.ws / ".factory").mkdir(parents=True)
        (self.ws / ".factory" / "state.json").write_text(
            json.dumps({"sprint_id": "003", "phase": "REWORK", "retry_count": 1}),
            encoding="utf-8",
        )

    def tearDown(self) -> None:
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def _invoke_in_process(self, payload: dict[str, Any]) -> tuple[int, dict[str, Any], float]:
        buf = io.StringIO()
        t0 = time.perf_counter()
        with patch.object(sys, "stdin", io.StringIO(json.dumps(payload))), patch.object(
            sys, "argv", ["hook_guard_and_telemetry.py"]
        ), redirect_stdout(buf):
            rc = hook_guard_and_telemetry.main()
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        return rc, json.loads(buf.getvalue().strip()), elapsed_ms

    def test_registry_upsert_atomic_fast_and_preserves_output_contract(self) -> None:
        tx_path = str(self.tmpdir / "session" / "transcript.jsonl")
        base_payload = {
            "cwd": str(self.ws),
            "conversationId": "conv-abc",
            "transcriptPath": tx_path,
            "modelName": "gemini-4-hydrogen-high",
        }
        rc1, out1, ms1 = self._invoke_in_process({**base_payload, "hookEventName": "PreToolUse", "toolCall": {"name": "read_file", "args": {"Path": "README.md"}}})
        self.assertEqual(rc1, 0)
        self.assertEqual(out1, {"decision": "allow"})
        self.assertLess(ms1, 50.0, f"Hook registry write too slow: {ms1:.2f}ms")

        reg_path = self.ws / ".factory" / "usage_sessions.json"
        self.assertTrue(reg_path.is_file())
        self.assertEqual(list((self.ws / ".factory").glob("*.tmp")), [])
        reg1 = json.loads(reg_path.read_text(encoding="utf-8"))
        entry1 = reg1["conv-abc"]
        for field in ("transcript_path", "model", "sprint_id", "phase", "retry_count", "node", "branch", "first_seen", "last_seen"):
            self.assertIn(field, entry1)
        self.assertEqual(entry1["transcript_path"], tx_path)
        self.assertEqual(entry1["sprint_id"], "003")
        self.assertEqual(entry1["phase"], "REWORK")
        self.assertEqual(entry1["retry_count"], 1)

        rc2, out2, _ = self._invoke_in_process({**base_payload, "hookEventName": "PostToolUse", "toolCall": {"name": "read_file", "args": {"Path": "README.md"}}})
        self.assertEqual(rc2, 0)
        self.assertEqual(out2, {})
        reg2 = json.loads(reg_path.read_text(encoding="utf-8"))
        self.assertEqual(reg2["conv-abc"]["first_seen"], entry1["first_seen"])

        # Corrupt registry must be tolerated without breaking Stop output contract.
        reg_path.write_text("{corrupt json", encoding="utf-8")
        rc3, out3, _ = self._invoke_in_process({**base_payload, "hookEventName": "Stop", "terminationReason": "COMPLETE"})
        self.assertEqual(rc3, 0)
        self.assertEqual(out3, {"decision": "allow"})
        reg3 = json.loads(reg_path.read_text(encoding="utf-8"))
        self.assertIn("conv-abc", reg3)


class TestMonitorUiUsageV21(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.html = UI_HTML.read_text(encoding="utf-8")

    def test_no_external_http_resource_loads_outside_sdk(self) -> None:
        script_idx = self.html.index("<script>")
        app_start = self.html.index("var yd=[")
        non_sdk_text = self.html[:script_idx] + "\n" + self.html[app_start:]

        # External resource attributes/directives anywhere outside the bundled SDK.
        resource_re = re.compile(
            r"""(?:<script[^>]+src=|<link[^>]+href=|<img[^>]+src=|<iframe[^>]+src=|url\(|@import|fetch\()\s*['"]?https?://""",
            re.IGNORECASE,
        )
        self.assertIsNone(resource_re.search(non_sdk_text))

        allowed_ns = {"http://www.w3.org/2000/svg", "http://www.w3.org/1999/xlink"}
        found_urls = [
            u for u in re.findall(r"""https?://[^\s"'<>)]+""", non_sdk_text)
            if u not in allowed_ns
        ]
        self.assertEqual(found_urls, [], f"Unexpected external URLs outside bundled SDK: {found_urls}")

    @unittest.skipUnless(HAS_UI_USAGE, "w2 token usage UI not yet merged")
    def test_usage_hud_lenses_toggle_tab_and_all_12_charts(self) -> None:
        for hook in ('id="usage-hud"', 'id="usage-kpis"', 'id="usage-metric-toggle"', 'data-tab="usage"'):
            self.assertIn(hook, self.html, f"Missing required usage UI hook: {hook}")

        for lens in EXPECTED_USAGE_LENSES:
            self.assertIn(f'data-lens="{lens}"', self.html, f"Missing lens button: {lens}")
        for lbl in EXPECTED_USAGE_LENS_LABELS:
            self.assertIn(lbl, self.html, f"Missing lens label: {lbl}")

        for chart_id in EXPECTED_USAGE_CHARTS:
            self.assertIn(f'data-chart="{chart_id}"', self.html, f"Missing catalog chart: {chart_id}")

        self.assertIn("No usage data yet", self.html)

        m = re.search(r"<script>(.*)</script>", self.html, re.DOTALL)
        self.assertIsNotNone(m)
        node_bin = shutil.which("node")
        if node_bin and m is not None:
            proc = subprocess.run(
                [node_bin, "--check", "-"],
                input=m.group(1),
                text=True,
                capture_output=True,
                timeout=10,
            )
            self.assertEqual(proc.returncode, 0, f"monitor.html JS syntax error: {proc.stderr}")


if __name__ == "__main__":
    unittest.main()
