# OpenCode for Codex

Use `$opencode` in Codex to delegate a focused task to DeepSeek through the local [OpenCode CLI](https://opencode.ai/docs/cli/). Codex reviews the result and runs the checks.

| Request | OpenCode model | Typical use |
| --- | --- | --- |
| `$opencode flash` | `deepseek/deepseek-flash` | Quick reviews and targeted questions |
| `$opencode pro` | `deepseek/deepseek-v4-pro` | Design, debugging and implementation |

## Install

You need Codex, Python 3.9 or later, and OpenCode on your PATH. Tested on Linux with OpenCode 1.18.34. Run `opencode auth login` and choose DeepSeek if you have not connected it yet.

```sh
git clone https://github.com/SajjadKiani/codex-opencode-skill.git
cd codex-opencode-skill
skills="${CODEX_HOME:-$HOME/.codex}/skills"
mkdir -p "$skills"
ln -s "$PWD/opencode" "$skills/opencode"
python3 "$skills/opencode/scripts/delegate.py" --check
```

Keep the checkout in place. The symlink points to the skill inside it. The check lists the two permitted models without sending an inference request. It does not verify the API key or balance. Start a fresh Codex session if the skill is missing from the skill picker.

## Try it in Codex

```text
$opencode flash review src/parser.py for edge cases and verify the findings.
$opencode pro plan a migration from SQLite to PostgreSQL. Do not edit files.
$opencode pro fix the failing parser test. Limit edits to the parser and its tests.
```

Model choice and edit permission are independent. A Pro review still runs in read-only mode. To use the helper directly, run this from the target project.

```sh
python3 "${CODEX_HOME:-$HOME/.codex}/skills/opencode/scripts/delegate.py" --model flash <<'TASK'
Read README.md and summarize the setup instructions.
TASK
```

Add `--edit` for implementation, `--cwd PATH` to select a directory, or `--timeout SECONDS` to change the ten-minute task timeout.

## Scope and privacy

- The helper uses a temporary configuration, disables project configuration and external plugins, and checks that exactly the two DeepSeek models are visible before each request. Flash handles auxiliary model work. Your regular OpenCode defaults stay intact.
- The helper requests read, glob and search access. Edit mode also permits workspace writes. Shell commands and nested delegation are disabled. These tool rules do not provide filesystem isolation. Use a separate directory containing only the files you are comfortable sending to DeepSeek.
- Requests can incur API charges. OpenCode can retain local session history. Automatic session sharing is disabled. The helper uses your existing OpenCode authentication and needs no keys in the repository.
- A timeout or failure may leave partial edits. Inspect changes before retrying.

Run `python3 -m unittest discover -s tests -v` from the checkout to test with a simulated CLI and no inference calls.
