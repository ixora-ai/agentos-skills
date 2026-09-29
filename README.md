# agentos-skills

Agent Skills for operating an [Agno](https://github.com/agno-agi/agno) AgentOS from a coding agent such as Claude Code, Codex or Cursor.

| Path | What it is |
|---|---|
| `skills/use-agentos/` | The skill. This directory is what gets installed. |
| `skills/use-agentos/SKILL.md` | Entry point: preflight, instances and credentials, the default path per task, gotchas |
| `skills/use-agentos/references/` | Workflows and gotchas per area: runs, debugging, knowledge, memories, schedules, evals, approvals, components, auth |
| `skills/use-agentos/docs/api/` | Endpoint reference generated from the AgentOS OpenAPI spec, one file per tag |
| `skills/use-agentos/scripts/agentos.py` | The helper CLI (Python 3.11+ stdlib): instances, status, live OpenAPI browsing, authenticated calls |
| `tools/` | Repo-only: the reference AgentOS and the docs generator |
| `sandbox/` | A scratch project for trying an install; see [sandbox/README.md](sandbox/README.md) |

## Install

Use the [`skills`](https://github.com/vercel-labs/skills) CLI. It installs into the current project by default:

```bash
cd your-project
npx skills add ibmi-agi/agentos-skills -a claude-code codex cursor -y
```

- The repository is private. The CLI clones it with your git credentials: an authenticated `gh`, a git credential helper, or SSH.
- To install from a local checkout, pass its path instead: `npx skills add ../agentos-skills -a claude-code -y`.
- Add `-g` to install for your user instead of the project.
- Set `DISABLE_TELEMETRY=1` to turn off the CLI's usage reporting.

For a project install, the files land in `.agents/skills/use-agentos/` (read by Codex, Cursor and other agents). Claude Code gets a symlink at `.claude/skills/use-agentos`. The CLI also writes a `skills-lock.json`. Update with `npx skills update`, and remove with `npx skills remove use-agentos`.

## What the skill does

It teaches the agent to drive any running AgentOS through its HTTP API:

- Run agents, teams and workflows: one-shot, streamed, in the background with polling, cancelled, or continued after a human-in-the-loop pause.
- Debug runs from sessions, run records and traces.
- Manage knowledge, memories, learnings, schedules, evals, approvals and stored components.
- Find the exact endpoint and body for the instance in front of it, from the live `/openapi.json`, falling back to the bundled `docs/api/`.

Single requests go through the helper's `call` command. Multi-step work goes into a short, self-contained Python script that uses Agno's `AgentOSClient` and reads the URL and an optional token from `AGENTOS_URL` and `AGENTOS_TOKEN`. When an instance is registered with the path to its project source, the agent can go from an API result to the code that defines the component.

## Configuration and credentials

The helper keeps its state in `$XDG_CONFIG_HOME/agentos/` (default `~/.config/agentos/`; `$AGENTOS_CONFIG_DIR` overrides both):

- `config.toml` lists instances (`url`, optional `source`, optional `auth`) and the default instance. It holds no secrets and is safe to edit by hand.
- `credentials` holds tokens for instances that use `auth = { file = "..." }`. It is created with mode 0600, and the helper refuses to read it when its permissions are looser.

Each instance gets its token from one of three places:

| Source | Use for | Added with |
|---|---|---|
| `file` | Tokens minted for dev or staging | `--token-stdin` (piped or typed at a hidden prompt; never in argv) |
| `cmd` | Production or shared instances | `--auth-cmd 'op read op://...'` (1Password, Keychain, `pass`) |
| `env` | CI | `--auth-env VAR` |

The helper accepts all three token kinds as `Authorization: Bearer`: `OS_SECURITY_KEY`, service-account tokens (`agno_pat_...`), and JWTs. It never prints a token, and it refuses to send one over plain `http://` to a non-loopback host unless given `--allow-http`.

```bash
python3 skills/use-agentos/scripts/agentos.py --help
```

## Regenerating docs/api

`docs/api/` is generated from a reference AgentOS that turns on every optional router that can boot without provider credentials. It needs no model key. Regenerate it after an agno upgrade:

```bash
# Terminal 1: a local agno checkout, or pin a PyPI version in place of the path
uv run --no-project --with '<agno>/libs/agno[os,sqlite,mcp,a2a,openai]' --with greenlet \
  python tools/reference_os.py serve --port 7791

# Terminal 2
python3 tools/gen_api_docs.py --spec http://127.0.0.1:7791 --date "$(date +%F)"
```

`reference_os.py dump FILE` writes the spec without starting a server; pass the file to `gen_api_docs.py --spec FILE --agno-version X.Y.Z --date "$(date +%F)"`. Every generated file records the agno version and the date. The generator uses the helper's own OpenAPI code, so the generated docs and `agentos.py api show` always agree. When the agno version changes, also update `metadata.agno-version` in `SKILL.md`.

## License

MIT. See [LICENSE](LICENSE).
