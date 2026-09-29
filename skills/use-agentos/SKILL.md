---
name: use-agentos
description: >-
  Operate a running Agno AgentOS through its HTTP API, or with short Python
  scripts that use Agno's AgentOSClient. Covers listing and running agents,
  teams and workflows (streaming, background, cancel, human-in-the-loop
  continue), debugging runs with sessions and traces, and managing knowledge,
  memories, schedules, evals, approvals and components. Also registers
  AgentOS instances and their credentials. Use this skill whenever the user
  mentions AgentOS, a deployed or running Agno agent, team or workflow, or a
  run, session, trace, eval, knowledge base, memory, schedule or approval on
  one, or says something like "I have an AgentOS running at localhost:7777",
  even if they do not name Agno.
license: MIT
compatibility: Python 3.11+ (or uv) and network access to an AgentOS. SDK scripts need uv.
metadata:
  version: "0.1.0"
  agno-version: "3.0.10"
allowed-tools: Bash(python3 *agentos.py *) Bash(uv run *agentos.py *) Bash(curl:*) Bash(jq:*) Bash(ls:*) Bash(grep:*) Read Grep Glob
---

# use-agentos

An AgentOS is a FastAPI server that hosts Agno agents, teams and workflows and exposes them over REST. This skill drives any AgentOS from outside, through its HTTP API. It does not write Agno framework code.

Everything goes through the helper `scripts/agentos.py` (stdlib Python). Paths in this skill are relative to the skill directory, so run the helper by its full path, for example `python3 <skill-dir>/scripts/agentos.py status`. When `python3` is older than 3.11, run `uv run <skill-dir>/scripts/agentos.py ...` instead.

## Preflight

Before the first call in a task, find out which instance you are talking to and what it serves:

```bash
python3 scripts/agentos.py instances list      # configured instances; * marks the default
python3 scripts/agentos.py status              # /health + /info, and a token check on /config
```

Read these fields from `status`:

- `instance` and `url`: which configured instance you reached (`instances show` also says how it was chosen). Confirm that this is the server the user means before you change anything on it.
- `agno_version`: the bundled `docs/api/` was generated from agno 3.0.10. On any other version, trust the live spec (see "Finding the endpoint" below).
- `agent_count`, `team_count`, `workflow_count`: code-defined components only. Stored components (see [references/components.md](references/components.md)) show up in `GET /agents` but not here, so zero counts do not always mean an empty server.
- `auth_mode` (`none`, `security_key` or `jwt`) and `auth_check`: whether the token works.

The helper only talks to registered instances. When the user names a server that is not in `instances list`, register it first: `instances add NAME --url URL`, plus `--source PATH` when the project code is on this machine.

## Instances and credentials

Config lives in `$XDG_CONFIG_HOME/agentos/` (default `~/.config/agentos/`; `$AGENTOS_CONFIG_DIR` overrides both). `config.toml` holds the instances and is safe to read. `credentials` holds tokens with mode 0600.

```toml
default = "workbench"

[instances.workbench]
url = "http://localhost:7777"
source = "/home/devuser/acmedev/agentos-app"

[instances.staging]
url = "https://agentos.acmedev.example"
auth = { file = "staging" }
```

The helper picks the target in this order: `--instance NAME`, then `$AGENTOS_INSTANCE`, then the config default, then the only instance. It never guesses beyond that: with several instances and no default it stops and lists them, and with none configured it asks you to add one. When it stops, run `instances list` and ask the user which one to use.

All token kinds go out as `Authorization: Bearer`: the server's `OS_SECURITY_KEY`, a service-account token (`agno_pat_...`), or a JWT. Choose where the token lives by what the instance is:

| Instance | Auth source | Add it with |
|---|---|---|
| Local dev or staging, token minted for this use | `file` (the default) | `... instances add NAME --url URL --token-stdin` |
| Production or shared | `cmd`: a password-manager read | `... instances add NAME --url URL --auth-cmd 'op read op://acmedev/agentos/token'` |
| CI | `env` | `... instances add NAME --url URL --auth-env AGENTOS_CI_TOKEN` |
| Open local instance | none | `... instances add NAME --url URL` |

Rules for credentials. These are firm:

- Never echo, print or `cat` a token or the `credentials` file, and never put a token on a command line. The helper injects the header and refuses `-H Authorization`.
- A token only reaches the helper through a pipe or the user's own terminal. Pipe a freshly minted token straight into `instances add --token-stdin` (see [references/auth-instances.md](references/auth-instances.md)). When the user already has a token, ask them to run the `instances add ... --token-stdin` command in their own terminal, where it prompts without echo. Do not ask them to paste it into the chat.
- The helper refuses to send a token over `http://` to a non-loopback host. Pass `--allow-http` only when the user confirms the network is trusted.
- Use raw `curl` only against open instances. The curl lines in the docs use a `$AGENTOS_TOKEN` placeholder; do not export a real token to fill it in. Use the helper's `call` instead.

## Default path per task

| Task | Use |
|---|---|
| One request: list, get, a single run, create or delete one object | `python3 scripts/agentos.py call METHOD PATH ...` |
| Several dependent steps: stream and react, poll a background run, loop over inputs, batch evals | A short Python script with `AgentOSClient`, run with `uv run` |

A single call:

```bash
python3 scripts/agentos.py call POST /agents/helper/runs \
  --form message='Summarize the open tickets' --form stream=false --form user_id=devuser@acmedev
```

`call` prints the JSON body, pretty-printed (SSE streams pass through line by line). It takes `-q k=v` for query parameters, `--data` for a JSON body (`--data @file.json`, or `--data -` for stdin), and `--form k=v` for form fields. Exit codes: 0 ok, 1 other 4xx (or a redirect it would not follow), 2 usage, 3 not found, 4 auth, 5 unreachable, 6 server error. The helper also switches to JSON output when stdout is piped.

A script. Scripts use Agno's `AgentOSClient` and nothing else, so they run anywhere: do not import or shell out to this skill's helper from a script. Read the URL and an optional token from the environment, with the instance's URL (from `instances show`) as the default:

```python
#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = ["agno[os]==3.0.10"]   # match the server's agno_version from `status`
# ///
import asyncio, os
from agno.client import AgentOSClient

BASE_URL = os.environ.get("AGENTOS_URL", "http://localhost:7777")
TOKEN = os.environ.get("AGENTOS_TOKEN")
HEADERS = {"Authorization": f"Bearer {TOKEN}"} if TOKEN else None

async def main():
    client = AgentOSClient(base_url=BASE_URL, timeout=300)
    for question in ["What changed this week?", "Any open incidents?"]:
        run = await client.run_agent("helper", question, user_id="devuser@acmedev", headers=HEADERS)
        print(run.status, run.content)

asyncio.run(main())
```

Run it with `uv run script.py`, or make it executable. Against an open instance you can run it yourself. When the instance needs a token, never write the token into the script or set `AGENTOS_TOKEN` yourself: give the user the command to run in their own shell with `AGENTOS_TOKEN` set.

### AgentOSClient docs

Read the official Agno docs before using a client method that is not shown here:

- Guide, with examples: https://docs.agno.com/agent-os/client/agentos-client
- Reference, with every method and its parameters: https://docs.agno.com/reference/clients/agentos-client

Things about `AgentOSClient` that are easy to get wrong:

- The constructor takes no auth. Pass `headers=` on every call.
- Almost every method is async with no `a` prefix (`list_agents`, `run_agent`, `get_session_run`). Only `get_config`, `get_agent`, `get_team` and `get_workflow` are sync; each has an `a`-prefixed async twin.
- The default timeout of 60 s is too short for non-streamed runs and evals.
- The client needs `agno[os]`. Plain `agno` fails to import it.
- It does not cover schedules, approvals, components, learnings, service accounts, `/resume`, or checkpoints. For those, use `httpx` (installed with `agno[os]`) with the same base URL and headers.

## Finding the endpoint

Check the live spec first whenever an instance is running. Apps add their own routes, versions differ, and features can be turned off:

```bash
python3 scripts/agentos.py api tags                     # tags with op counts; marks disabled features
python3 scripts/agentos.py api list --tag sessions      # METHOD PATH OPERATION_ID SUMMARY
python3 scripts/agentos.py api show 'POST /agents/{agent_id}/runs'
```

The helper caches the spec per URL and only downloads it again after the server restarts (it checks `/health`), so repeated `api` calls are cheap. Pass `--refresh` if the spec looks stale.

`api show` dereferences the schema and prints the parameters, the body fields with their content type, the response fields, and a ready-to-edit `call` line and curl line. Values in angle brackets (`<name>`) are placeholders, and the example bodies contain only the required fields.

Read the bundled [docs/api/README.md](docs/api/README.md) and its per-tag files when no instance is reachable, or when you want to read ahead across a whole area. They cover 137 operations from agno 3.0.10 with every optional router turned on, so a given instance may lack some of them.

### AgentOS API docs

Read the official Agno API reference for what an endpoint is for, how auth and scopes apply, and anything the spec leaves out:

- API reference: https://docs.agno.com/reference-api/overview

Do not fetch `/openapi.json` directly: it is 1–3 MB. In scripts that should keep working, key operations by `METHOD /path`, not by operationId. OperationIds change between versions and can collide: `get_config` names both `GET /config` and a Components route.

## From an API result to the code

When the instance has a `source` path (shown by `status` and `instances show`), the component definitions are on this machine. Use it to answer "why does the agent do X", "which tools does it have" or "where is this configured":

```bash
python3 scripts/agentos.py call GET /agents/helper     # runtime view: model, tools, db, knowledge
grep -rn --include='*.py' -e 'id="helper"' -e "id='helper'" -e 'name="Helper"' <source>
```

An Agno component id is either set with `id=` or derived from its `name`, so search for both. The `AgentOS(...)` call in the source shows which optional features are enabled: `tracing=`, `scheduler=`, `db=`, `knowledge=`, `registry=`, `authorization=`. When the API cannot explain a failure, check the server's own logs next: the process console, or `docker logs` for a container. The source shows how the server is started.

To add `source` to an instance you already registered, run `instances add NAME --url URL --source PATH --force`. `--force` replaces the whole entry, so repeat the auth flag: `--auth-file NAME` keeps a token that was stored with `--token-stdin`.

## References

Load only what the task needs; usually one file is enough.

| Read | When |
|---|---|
| [references/runs.md](references/runs.md) | Running agents, teams or workflows: streaming, background runs and polling, reconnecting a stream, cancel, HITL continue, files, follow-ups and regenerate |
| [references/debugging.md](references/debugging.md) | A run failed or behaved oddly; reading sessions, run records, traces and span trees; metrics |
| [references/knowledge.md](references/knowledge.md) | Uploading content, checking ingestion, searching, handling several knowledge bases |
| [references/memories.md](references/memories.md) | User memories and learnings: create, list, edit, delete, optimize |
| [references/schedules.md](references/schedules.md) | Recurring runs: create, test, enable and disable, read run history |
| [references/evals.md](references/evals.md) | Accuracy, agent-as-judge, reliability and performance evals, and reading scores |
| [references/approvals.md](references/approvals.md) | A run is waiting on an admin approval, or you need to list or resolve approvals |
| [references/components.md](references/components.md) | DB-backed component configs and versions, the registry, database migrations |
| [references/auth-instances.md](references/auth-instances.md) | Adding or rotating credentials, minting service-account tokens, scopes, 401 and 403 errors, JWT user isolation |

## Gotchas

- **Run, continue and resume bodies are form fields, not JSON.** A JSON body gets 422 `body.message: Field required`. Use `--form`. Booleans are the strings `true` and `false`. Structured values (`tools`, `session_state`, `metadata`, `output_schema`) go in as a JSON string inside one form field. Most other write endpoints take JSON (`--data`). The exceptions are knowledge uploads and updates, which are forms.
- **`--form k=@path` uploads a file.** It is not "read the value from a file". A value that starts with `@` is always treated as a path, so a message such as `@helper hello` needs a leading space or a script.
- **`stream` defaults to `true`.** A streamed run that is not in the background is cancelled when the connection drops. Use `stream=false` for one-shot calls, and `background=true` for anything long. See [references/runs.md](references/runs.md).
- **HTTP 200 does not mean the run succeeded.** When the model call fails, the response is still 200, with `"status": "ERROR"` and the error text in `content`. Streams report the failure as a `RunError` event. Always check `status`.
- **An HTTP error body is `{"detail": ...}`, not a run.** It has no `status`, `run_id` or `content`, so read the HTTP status code first. `detail` is a string for most errors; on 422 it is an array of `{type, loc, msg, input}` objects, one per bad field (`loc` such as `["body", "message"]`).
- **Keep both `run_id` and `session_id`.** Getting a run, listing runs, continuing and resuming all need `session_id`.
- **Several databases or knowledge bases.** Data endpoints then need `db_id` (and sometimes `table`), and knowledge endpoints need `knowledge_id`. Take the ids from `GET /config` (`databases`, `knowledge.knowledge_instances[].id`). Without them you get a 400 that lists the valid ids.
- **List responses are paginated** as `{"data": [...], "meta": {"page", "limit", "total_pages", "total_count"}}`, with `page` starting at 1 and `limit` usually 20 (100 on schedules, approvals and learnings). `GET /agents`, `/teams`, `/workflows`, the run lists and `/memory_topics` return bare arrays.
- **503 `... not available`** means the feature is not enabled on this server (`api tags` marks it). It is not an auth problem. A 404 on a whole route family means an older agno, or an app that does not mount it.
- **A default service-account token cannot `GET /agents`.** It gets 403 because it lacks `agents:read`. `GET /config` lists the agents, teams and workflows with `config:read`, but only code-defined ones; stored components need `GET /components` (`components:read`). A 403 body names the missing scope.
- **`/health`, `/info` and `/openapi.json` are always open.** `/config` and everything else follow `auth_mode`.
- **Evals and schedule triggers block** until the work finishes. `call` waits 300 s by default; raise `--timeout` for large evals.
- **Destructive calls need the user's confirmation first.** Say what will be removed and on which instance. This covers every `DELETE`, `DELETE /knowledge/content` (it wipes the whole knowledge base), `POST /optimize-memories` (it rewrites memories unless `apply` is false), `DELETE /learnings/users/{user_id}`, and `POST /databases/*/migrate`. The bulk deletes take ids, not filters: list the targets, show them to the user, then delete.
- **Read back after every change.** Get the object you created or changed, poll the run or the ingestion status, or check the newest trace.
