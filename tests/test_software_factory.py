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


if __name__ == "__main__":
    unittest.main()
