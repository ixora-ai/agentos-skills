# Sandbox

A scratch project for installing `use-agentos` with project scope and trying it against a real AgentOS. Everything the install writes here is ignored by git (see `.gitignore`); only this README and `.gitignore` are tracked.

The commands below run from this `sandbox/` directory. To install into any other project, run them from that project and pass the checkout's absolute path instead of `../`.

## 1. Install the skill

Pick one source.

**From GitHub.** The repository is private, so the `skills` CLI needs your git credentials: an authenticated `gh` (`gh auth status`), a git credential helper, or an SSH key with access to `ixora-ai/agentos-skills`.

```bash
DISABLE_TELEMETRY=1 npx -y skills add ixora-ai/agentos-skills -a claude-code bob -y
```

**From this checkout.** Use this to test local changes before pushing them:

```bash
DISABLE_TELEMETRY=1 npx -y skills add ../ -a claude-code bob -y
```

Project scope is the default, so nothing is written to your home directory. `-a` picks the agents to install for: here Claude Code and IBM Bob. Add others by name, such as `codex` or `cursor`. `-y` skips the prompts. `DISABLE_TELEMETRY=1` turns off the CLI's usage reporting.

The install copies the skill once into `.agents/skills/` and links it for each agent, so the sandbox re-reads the copy, not your working tree. After you edit the skill, run the `add` command again to pick up the changes.

## 2. Verify the install

```bash
ls -la .agents/skills/ .claude/skills/ .bob/skills/
npx skills list --json
python3 .agents/skills/use-agentos/scripts/agentos.py --help
```

You should see:

- `.agents/skills/use-agentos/`, holding `SKILL.md`, `references/`, `docs/api/` and `scripts/agentos.py`. Codex and Cursor read it from here.
- `.claude/skills/use-agentos` and `.bob/skills/use-agentos`, symlinks to `../../.agents/skills/use-agentos`, for Claude Code and Bob.
- `skills-lock.json`, which records the source.

With `-a claude-code` alone there is no shared copy: the skill is copied straight into `.claude/skills/use-agentos/`, and the helper path below becomes `.claude/skills/use-agentos/scripts/agentos.py`.

The agents column of `npx skills list` may not name every agent you passed with `-a`, because several agents read the same `.agents/skills/` copy. That does not mean the install failed.

If `python3` is older than 3.11, run the helper with `uv run .agents/skills/use-agentos/scripts/agentos.py --help` instead.

## 3. Register an instance

Keep the sandbox's instance config separate from your real one by pointing the helper at a local config directory. Start your agent from the same shell so it inherits the setting. `AGENTOS_CONFIG_DIR` moves only the helper's config; exporting `XDG_CONFIG_HOME` instead would also hide the config of `gh`, git and other tools from the agent.

```bash
export AGENTOS_CONFIG_DIR="$PWD/.config/agentos"
H=".agents/skills/use-agentos/scripts/agentos.py"

python3 $H instances add workbench --url http://localhost:7777    # an open local AgentOS
python3 $H status
```

`status` should report `health: 200`, the agno version, `auth_mode` and the component counts.

For a server that needs a token, add `--token-stdin` and type or paste the token at the hidden prompt. It is stored in `.config/agentos/credentials` with mode 0600. Never put it on the command line:

```bash
python3 $H instances add staging --url https://agentos.acmedev.example --token-stdin
```

No AgentOS at hand? Start the repo's reference server from the repository root. It needs no model key. Every API route works, but runs end with a model error:

```bash
uv run --no-project --with 'agno[os,sqlite,mcp,a2a,openai]==3.0.10' --with greenlet \
  python tools/reference_os.py serve --port 7791
# then, from sandbox/:
python3 $H instances add reference --url http://127.0.0.1:7791 --default
```

## 4. Try it

Start your agent in this directory (`claude`, or open it in Bob) and try prompts like these:

- "I have an AgentOS running at localhost:7777. What agents does it have, and what tools does each one use?"
- "Run the helper agent with 'Summarize what you can do' and show me the trace for that run."
- "Start a background run on the helper agent, poll it until it finishes, then show the session's runs."
- "Add a memory for devuser@acmedev saying they prefer short answers, then list their memories."

Check that the agent loads the skill and runs `status` before its first call. It should use `call` with `--form` for runs, and should never print a token.

## Clean up

```bash
npx skills remove use-agentos -y
rm -rf .config
```

To reinstall from scratch, delete `.agents/`, `.claude/`, `.bob/` and `skills-lock.json`.
