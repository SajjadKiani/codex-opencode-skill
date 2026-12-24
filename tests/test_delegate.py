"""Offline command-line tests using a temporary OpenCode executable."""

import json
import os
from pathlib import Path
import subprocess
import sqlite3
import sys
import tempfile
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / "opencode/scripts/delegate.py"
FLASH = "deepseek/deepseek-flash"
PRO = "deepseek/deepseek-v4-pro"

STUB = r'''#!/usr/bin/env python3
import json, os, pathlib, sys
assert sys.argv[1] == "--pure"
assert pathlib.Path.cwd() == pathlib.Path(os.environ["PWD"])
assert os.environ["OPENCODE_DISABLE_PROJECT_CONFIG"] == "1"
assert "OPENCODE_CONFIG" not in os.environ
assert "OPENCODE_CONFIG_DIR" not in os.environ
if sys.argv[2] == "models":
    print(os.environ["STUB_MODELS"])
    sys.exit()
assert sys.argv[2] == "run"
config = json.loads(os.environ["OPENCODE_CONFIG_CONTENT"])
pathlib.Path("run.json").write_text(json.dumps({
    "args": sys.argv[3:], "config": config, "stdin": sys.stdin.read()
}))
print(json.dumps({"type":"reasoning", "part":{"text":"internal"}}))
print(json.dumps({"type":"text", "part":{"text":"result"}}))
if os.getenv("STUB_ERROR"):
    print(json.dumps({"type":"error","error":{"message":"secret payload"}}))
'''


class DelegateTest(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name).resolve()
        self.target = self.root / "work space"
        self.target.mkdir()
        self.record = self.target / "run.json"
        stub = self.root / "opencode"
        stub.write_text(STUB)
        stub.chmod(0o755)
        self.env = dict(os.environ, PATH=str(self.root) + os.pathsep + os.environ["PATH"],
                        STUB_MODELS=FLASH + "\n" + PRO, OPENCODE_CONFIG="other.json",
                        OPENCODE_CONFIG_DIR="/wrong/path", PWD=str(self.root), XDG_STATE_HOME=str(self.root / "state"))

    def call(self, *args, task="--model unrelated\n$(exit 1)"):
        return subprocess.run([sys.executable, str(SCRIPT), "--cwd", str(self.target), *args],
                              cwd=self.root, env=self.env, input=task, capture_output=True, text=True)

    def test_modes(self):
        for args, model, agent in [
            ([], FLASH, "plan"),
            (["--edit"], FLASH, "build"),
            (["--model", "flash"], FLASH, "plan"),
            (["--model", "pro"], PRO, "plan"),
            (["--model", "pro", "--edit"], PRO, "build"),
        ]:
            with self.subTest(args=args):
                result = self.call(*args)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout.strip(), "result")
                run = json.loads(self.record.read_text())
                self.assertEqual(run["args"][:-2], ["--dir", str(self.target), "--model", model,
                                              "--agent", agent, "--format", "json"])
                self.assertEqual(run["stdin"], "--model unrelated\n$(exit 1)")
                conf = run["config"]
                self.assertEqual(conf["enabled_providers"], ["deepseek"])
                self.assertEqual(conf["model"], model)
                self.assertEqual(conf["small_model"], FLASH)
                self.assertEqual(conf["permission"]["*"], "deny")
                self.assertEqual(conf["permission"]["edit"] == "deny", agent == "plan")

    def test_success_failure_and_privacy(self):
        dbpath = self.root / "state/codex-opencode/board.db"
        self.assertEqual(self.call("--check").returncode, 0)
        self.assertFalse(dbpath.exists())
        self.assertEqual(self.call("--title","Audit",task="private prompt").returncode,0)
        self.env["STUB_ERROR"] = "1"
        self.assertNotEqual(self.call("--title","Fail").returncode,0)
        conn = sqlite3.connect(dbpath)
        self.addCleanup(conn.close)
        self.assertEqual(conn.execute("SELECT title,state,error IS NULL FROM tasks ORDER BY id").fetchall(),
                         [("Audit","review",1),("Fail","review",0)])
        self.assertNotIn("private prompt","".join(conn.iterdump()))

    def test_check_does_not_run(self):
        self.assertEqual(self.call("--check").returncode, 0)
        self.assertFalse(self.record.exists())

    def test_reject_unexpected_catalog(self):
        for models in [FLASH, PRO, "", FLASH + "\n" + PRO + "\nother/free"]:
            self.env["STUB_MODELS"] = models
            self.assertNotEqual(self.call().returncode, 0)
            self.assertFalse(self.record.exists())

    def test_invalid_request(self):
        self.assertNotEqual(self.call("--model", "other").returncode, 0)
        self.assertNotEqual(self.call(task=" ").returncode, 0)
        self.assertFalse(self.record.exists())

    def test_error_event_suppresses_partial_result(self):
        self.env["STUB_ERROR"] = "1"
        result = self.call()
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stdout, "")
        self.assertNotIn("secret payload", result.stderr)
