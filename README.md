# OpenCode for Codex

Delegate a coding task from Codex to DeepSeek through the [OpenCode CLI](https://opencode.ai/docs/cli/), then follow the run on a local Kanban board. Codex checks the result before marking it done.

![OpenCode Kanban board showing sample tasks in Queued, In progress, Review and Done](docs/kanban.png)

## Quick start

You need Git, Codex, Python 3.9 or later with SQLite, and `opencode` on your PATH. The helper detects OpenCode 1.x and 2.x automatically. It uses `--pure` on 1.x and a private `--standalone` server on 2.x. Tested on Linux with 1.19.6 and 2.6.7. If you haven't connected DeepSeek yet, run `opencode auth login` and choose DeepSeek.

```sh
git clone https://github.com/SajjadKiani/codex-opencode-skill.git
cd codex-opencode-skill
skills="${CODEX_HOME:-$HOME/.codex}/skills"
mkdir -p "$skills"
ln -s "$PWD/opencode" "$skills/opencode"
python3 "$skills/opencode/scripts/delegate.py" --check
python3 "$skills/opencode/scripts/board.py" serve
```

Open **[the local board](http://127.0.0.1:8757/)**. Leave the server running while you use the dashboard. The runner records task history even when the dashboard is offline.

The check lists the two allowed models without making a paid inference request. It doesn't test the API key or account balance. If `$opencode` is missing from the skill picker, start a new Codex session.

**Already installed?** Keep the original checkout in place. Run `git pull --ff-only` there, then start or restart the board. The symlink picks up updates automatically.

## Give Codex a task

New tasks use **DeepSeek V4.1 Flash 1214** for planning, review and implementation. The skill uses OpenCode’s `deepseek/deepseek-flash` ID, which tracks [DeepSeek’s current Flash release](https://api-docs.deepseek.com/quick_start/pricing/). The provider can update that alias. Ask for Pro explicitly to use DeepSeek V4 Pro. Existing cards keep their selected model.

| Model | Example prompt |
| --- | --- |
| DeepSeek V4.1 Flash 1214 (default) | `$opencode review src/parser.py for malformed input. Verify the findings.` |
| DeepSeek V4 Pro | `$opencode pro fix the empty-input bug. Edit only src/parser.py and its tests.` |

Each delegation creates a card. To plan work ahead of time, select **New task**, enter a project and instructions, and choose an agent and access level. Open the queued card, select **Copy Codex prompt**, and paste it into Codex in the intended workspace. The project name is a label. Check the working directory before starting.

**Queueing a card is free.** The browser can't launch commands. Starting a run through Codex or the CLI can incur DeepSeek charges.

| Column | What happens |
| --- | --- |
| Queued | The task is assigned and waiting for a runner. |
| In progress | A runner has claimed the card. A second runner cannot claim the same task. |
| Review | OpenCode has finished. Check the answer, diff and tests. Failed or interrupted runs appear here with an error. Inspect partial edits before choosing **Requeue**. |
| Done | You or Codex verified the result. Choose **Reopen** to return it to Review. |

Filter by project or agent, press `/` to search, or open **Activity** for the timeline. Each card has a local link such as [OC-003](http://127.0.0.1:8757/#OC-003).

## Run from the terminal

From the target project, pass the instructions on standard input. Use a short, non-sensitive title for the card.

```sh
scripts="${CODEX_HOME:-$HOME/.codex}/skills/opencode/scripts"
python3 "$scripts/delegate.py" --title "Review parser edge cases" <<'TASK'
Review src/parser.py for malformed input. Give a minimal failing example.
TASK
python3 "$scripts/board.py" list
```

Omit `--model` for Flash or pass `--model pro` for Pro. This applies to both `delegate.py` and `board.py add`.

To claim an existing card, replace `--title` with `--task 3` for OC-003. Match its model and access level, and supply the prompt on standard input. The runner prints the response in the terminal. Use `--edit` for implementation, `--cwd PATH` to select a workspace, or `--timeout SECONDS` to change the ten-minute timeout.

| Action | Command |
| --- | --- |
| Inspect a card | `python3 "$scripts/board.py" show 3` |
| Record verification | `python3 "$scripts/board.py" done 3 --note "Parser regression tests passed"` |
| Return a reviewed task to the queue | `python3 "$scripts/board.py" requeue 3` |
| Reopen a completed task | `python3 "$scripts/board.py" reopen 3` |

## Optional dashboard settings

- **Change the port** with `python3 "$scripts/board.py" serve --port 9000`. Open the address printed by the server.
- **Follow sessions started outside Codex** with `python3 "$scripts/board.py" serve --observe`. This reads metadata for new top-level sessions from OpenCode's local SQLite database. It supports both 1.x and 2.x session tables, including databases that contain both. Other models may appear in observed sessions. The delegation helper still allows only `deepseek/deepseek-flash` and `deepseek/deepseek-v4-pro`.
- **Start at login on Linux** with the optional [systemd user service](examples/opencode-board.service). From the checkout, run the following commands if you use the default skill directory. For a custom `CODEX_HOME`, adjust the service path before enabling it.

```sh
mkdir -p ~/.config/systemd/user
cp -n examples/opencode-board.service ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now opencode-board.service
```

Stop a manually launched server first to free the port. The example service tracks skill runs only. To include native sessions, append `--observe` to its `ExecStart` line, reload systemd and restart the service. Disable automatic startup with `systemctl --user disable --now opencode-board.service`.

## Privacy and permissions

- The board listens on `127.0.0.1` and has no login. Use it on a trusted personal machine. Other local processes can access the board.
- Cards, notes and history live in `$XDG_STATE_HOME/codex-opencode/board.db`, defaulting to `~/.local/state/codex-opencode/board.db`. Keep secrets out of titles, projects and notes. Observed session titles can include prompt excerpts.
- The helper uses your existing OpenCode authentication and a temporary configuration. It disables project configuration, external plugins, shell commands, nested delegation and automatic session sharing. Flash handles auxiliary model work. Your regular OpenCode defaults stay intact.
- Agents can read and search workspace files. Edit mode also permits writes. Use a separate directory containing only material authorized for DeepSeek. OpenCode can retain its own session history.

## Tests

Run `python3 -m unittest discover -s tests -v` from the checkout. The tests use a simulated CLI and temporary databases. They cover model restrictions, task permissions, concurrent claims, failure recovery, session observation and the local HTTP API without inference calls.
