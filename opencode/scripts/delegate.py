#!/usr/bin/env python3
"""Run one OpenCode task with a per-process DeepSeek-only configuration."""

import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

import board

MODELS = {"flash": "deepseek/deepseek-flash", "pro": "deepseek/deepseek-v4-pro"}


def environment(config_dir, model, edit):
    # Keep OpenCode's normal data directory for its credential store.
    env = {k: v for k, v in os.environ.items() if not k.startswith("OPENCODE_")}
    files = {"*": "allow", "*.env": "deny", "*.env.*": "deny",
             "*.pem": "deny", "*.key": "deny"}
    # 2.x can evaluate paths relative to the workspace root.
    for directory in (".git", "_secret", ".ssh"):
        files[f"{directory}/*"] = files[f"*/{directory}/*"] = "deny"
    permissions = {"*": "deny", "read": files, "glob": "allow", "grep": "allow",
                   "edit": files if edit else "deny"}
    config = {
        "enabled_providers": ["deepseek"],
        "provider": {"deepseek": {"whitelist": [m.split("/")[1] for m in MODELS.values()]}},
        "model": model,
        "small_model": MODELS["flash"],
        "permission": permissions,
        "share": "disabled",
        "autoupdate": False,
        "lsp": False,
        "formatter": False,
    }
    env.update(XDG_CONFIG_HOME=config_dir, OPENCODE_DISABLE_PROJECT_CONFIG="1",
               OPENCODE_DISABLE_EXTERNAL_SKILLS="1", OPENCODE_DISABLE_CLAUDE_CODE="1",
               OPENCODE_CONFIG_CONTENT=json.dumps(config))
    return env


def invoke(exe, args, env, cwd, timeout=45, prompt=""):
    result = subprocess.run([exe, *args], env=env, cwd=cwd, timeout=timeout,
                            input=prompt, capture_output=True, text=True)
    if result.returncode:
        command = args[1] if args[0] == "--pure" else args[0]
        # Avoid echoing raw provider payloads, credentials, or source files.
        raise RuntimeError(f"OpenCode {command} exited with status {result.returncode}. "
                           "Check the CLI version, connection and DeepSeek login.")
    return result.stdout


def cli_commands(exe, env, cwd):
    # Detect before inference. Never retry a potentially billable run with different flags.
    version = invoke(exe, ["--version"], env, cwd).strip()
    match = re.fullmatch(r"(?:opencode\s+)?v?([12])\.\d+\.\d+(?:[-+][\w.+-]+)?", version, re.I)
    if not match:
        raise RuntimeError("Expected OpenCode 1.x or 2.x. Check opencode --version.")
    if match[1] == "1":
        return ["--pure", "models"], ["--pure", "run", "--dir", str(cwd)]
    # A private 2.x server inherits our isolated configuration and process cwd.
    return ["models", "--standalone"], ["run", "--standalone"]


def answer(events):
    messages = []
    for line in events.splitlines():
        if not line.strip():
            continue
        event = json.loads(line)
        part = event.get("part") or {}
        if event.get("type") == "error":
            raise RuntimeError("OpenCode returned an error. Check the DeepSeek account and model availability.")
        if event.get("type") == "text" and part.get("text"):
            messages.append(part["text"])
        if event.get("type") == "step_finish" and part.get("reason") in ("length", "error", "content-filter"):
            raise RuntimeError("OpenCode stopped before completing the task.")
    if not messages:
        raise RuntimeError("OpenCode returned no answer.")
    return "\n".join(messages)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", choices=MODELS, default=board.DEFAULT_MODEL,
                        help="Default: DeepSeek V4.1 Flash 1214. Use pro for DeepSeek V4 Pro.")
    parser.add_argument("--edit", action="store_true", help="Allow workspace edits. Shell remains disabled.")
    assignment = parser.add_mutually_exclusive_group()
    assignment.add_argument("--task", type=int, help="Claim a queued Kanban card by number")
    assignment.add_argument("--title", help="Short Kanban title, separate from the private prompt")
    parser.add_argument("--cwd", type=Path, default=Path.cwd())
    parser.add_argument("--check", action="store_true", help="Check CLI model visibility without inference.")
    parser.add_argument("--timeout", type=int, default=600, help="Task timeout in seconds")
    args = parser.parse_args()
    if not args.cwd.is_dir() or args.timeout < 1:
        parser.error("Use an existing directory and a positive timeout.")
    args.cwd = args.cwd.resolve()
    exe = shutil.which("opencode")
    if not exe:
        parser.error("Install the OpenCode CLI and add it to PATH.")
    prompt = ""
    if not args.check:
        if sys.stdin.isatty():
            parser.error("Pipe a task on standard input.")
        prompt = sys.stdin.read().strip()
        if not prompt:
            parser.error("Provide a nonempty task on standard input.")
    model = MODELS[args.model]
    if args.check:
        run(exe, args, model, prompt)
        return
    with board.database() as db:
        if args.task is not None:
            key = args.task
            title = board.claim(db, key, args.model, args.edit)
        else:
            title = args.title or ("Implement changes" if args.edit else "Review workspace")
            key = board.create(db, title, args.cwd.name[:100] or "Workspace", args.model, args.edit)
            board.claim(db, key, args.model, args.edit)
    print(f"OpenCode board · OC-{key:03}", file=sys.stderr, flush=True)
    failure = "Run failed. Check the runner and inspect any partial changes."
    try:
        run(exe, args, model, prompt, key, title)
        failure = None
    except subprocess.TimeoutExpired:
        failure = "Run timed out. Check for partial changes."
        raise
    finally:
        with board.database() as db:
            board.finish(db, key, failure)


def run(exe, args, model, prompt, key=None, title=""):
    with tempfile.TemporaryDirectory(prefix="codex-opencode-") as config_dir:
        env = environment(config_dir, model, args.edit)
        # The CLI may prefer the inherited shell PWD over the process cwd.
        env["PWD"] = str(args.cwd)
        models_cmd, run_cmd = cli_commands(exe, env, args.cwd)
        visible = set(invoke(exe, models_cmd, env, args.cwd).split())
        if visible != set(MODELS.values()):
            raise RuntimeError("Expected exactly DeepSeek V4.1 Flash 1214 and V4 Pro. Check OpenCode version and login.")
        if args.check:
            print("\n".join(sorted(visible)))
            return
        agent = "build" if args.edit else "plan"
        print(f"Delegating via {agent} to {model}", file=sys.stderr, flush=True)
        events = invoke(exe, [*run_cmd, "--model", model,
                              "--agent", agent, "--format", "json", "--title", f"OC-{key:03} · {title}"],
                        env, args.cwd, args.timeout, prompt)
        print(answer(events))


if __name__ == "__main__":
    try:
        main()
    except subprocess.TimeoutExpired:
        sys.exit("OpenCode timed out. Check for partial changes before retrying.")
    except (RuntimeError, OSError, ValueError) as error:
        sys.exit(str(error))
