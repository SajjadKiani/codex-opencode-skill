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
version = os.environ.get("STUB_VERSION", "1.19.6")
if sys.argv[1:] == ["--version"]:
    print(version)
    sys.exit()
if "2.6.7" in version:
    command = sys.argv[1]
    assert sys.argv[2] == "--standalone"
    assert "--pure" not in sys.argv and "--dir" not in sys.argv
else:
    assert version == "1.19.6"
    assert sys.argv[1] == "--pure"
    command = sys.argv[2]
assert pathlib.Path.cwd() == pathlib.Path(os.environ["PWD"])
assert os.environ["OPENCODE_DISABLE_PROJECT_CONFIG"] == "1"
assert os.environ["OPENCODE_DISABLE_CLAUDE_CODE"] == "1"
assert "OPENCODE_CONFIG" not in os.environ
assert "OPENCODE_CONFIG_DIR" not in os.environ
if command == "models":
    print(os.environ["STUB_MODELS"])
    sys.exit()
assert command == "run"
with open("calls", "a") as calls:
    print(command, file=calls)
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

    def test_legacy_modes(self):
        self.check_modes(["--dir", str(self.target)])

    def test_standalone_modes(self):
        self.env["STUB_VERSION"] = "opencode v2.6.7"
        self.check_modes([])

    def check_modes(self, directory_args):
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
                self.assertEqual(run["args"][:-2], [*directory_args, "--model", model,
                                              "--agent", agent, "--format", "json"])
                self.assertEqual(run["stdin"], "--model unrelated\n$(exit 1)")
                conf = run["config"]
                self.assertEqual(conf["enabled_providers"], ["deepseek"])
                self.assertEqual(conf["model"], model)
                self.assertEqual(conf["small_model"], FLASH)
                self.assertEqual(conf["permission"]["*"], "deny")
                files = conf["permission"]["read"]
                for pattern in (".git/*", "_secret/*", ".ssh/*", "*/_secret/*", "*.env"):
                    self.assertEqual(files[pattern], "deny")
                self.assertEqual(conf["permission"]["edit"], "deny" if agent == "plan" else files)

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

    def test_v2_check_and_failure_do_not_retry(self):
        self.env.update(STUB_VERSION="2.6.7", STUB_ERROR="1")
        self.assertEqual(self.call("--check").returncode, 0)
        self.assertFalse(self.record.exists())
        result = self.call()
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stdout, "")
        self.assertNotIn("secret payload", result.stderr)
        self.assertEqual((self.target / "calls").read_text(), "run\n")

    def test_unknown_version_stops_before_inference(self):
        for version in ("opencode v3.0.0", "", "invalid version"):
            self.env["STUB_VERSION"] = version
            result = self.call()
            self.assertIn("opencode --version", result.stderr)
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
