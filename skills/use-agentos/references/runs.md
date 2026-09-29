# Runs: agents, teams and workflows

Field-level detail for every route is in [../docs/api/agents.md](../docs/api/agents.md), [../docs/api/teams.md](../docs/api/teams.md) and [../docs/api/workflows.md](../docs/api/workflows.md). This file covers how the calls fit together.

## Discover what can run

```bash
python3 scripts/agentos.py call GET /agents             # bare array; needs agents:read
python3 scripts/agentos.py call GET /agents/helper      # model, tools, instructions, db, knowledge
python3 scripts/agentos.py call GET /teams/crew         # includes members
python3 scripts/agentos.py call GET /workflows/pipeline # includes steps
```

If `GET /agents` returns 403 (a default service-account token), read the `agents`, `teams` and `workflows` arrays from `GET /config` instead. `/config` lists code-defined components only; stored ones need `GET /components` (`components:read`).

## The four run shapes

`POST /{agents|teams|workflows}/{id}/runs` takes form fields: `message` (required), `stream`, `background`, `session_id`, `user_id`, `version`, and for agents and teams `files`. The combination of `stream` and `background` sets what you get back:

| `stream` | `background` | Response | Survives a dropped connection |
|---|---|---|---|
| `false` | `false` | 200, the whole run as JSON | n/a |
| `true` (default) | `false` | SSE; the run executes inline | No: the run is cancelled |
| `false` | `true` | 202 `{run_id, session_id, status: "PENDING"}` | Yes; poll for the result |
| `true` | `true` | SSE with an `event_index` on every event | Yes; reconnect with `/resume` |

Default to `stream=false` for anything you only need the answer from. Use `background=true` for runs that may take minutes. Background runs need a database on the component; without one you get 400.

## One-shot run and conversations

```bash
python3 scripts/agentos.py call POST /agents/helper/runs \
  --form message='Draft the release note' --form stream=false \
  --form session_id=release-notes --form user_id=devuser@acmedev
```

- Read `status` first (`COMPLETED`, `ERROR`, `PAUSED`, ...), then `content`. `metrics` has token counts, and `tools` has every tool call with its arguments and result.
- Send the same `session_id` again to continue the conversation. Leave it out and the server creates a new session; the response tells you its id.
- Extra form fields are passed to the run: `session_state`, `dependencies`, `metadata` (must be a JSON object), `knowledge_filters`, and `output_schema` (a JSON Schema; the run returns structured `content`). Send each as a JSON string: `--form 'metadata={"ticket": "ACME-42"}'`.
- Files: `--form files=@report.pdf` sends multipart. Repeat it for several files.
- `version=N` runs a specific stored component version (see [components.md](components.md)). It is an integer on agno 3.x.

## Streaming

`call` passes SSE through unchanged. Each event is `event: <Name>` followed by one `data: <json>` line:

- `RunContent` events carry deltas. `RunCompleted` carries the full `content` and `metrics`.
- Stop on a terminal event: `RunCompleted`, `RunError`, `RunCancelled` or `RunPaused`. Teams prefix these with `Team` (`TeamRunCompleted`). Workflows use `WorkflowCompleted`, `WorkflowError` and so on. A team's member-agent events appear inline with their own `agent_id`.
- A failure mid-stream arrives as a `RunError` event with `content` and `error_type`. It is not an HTTP error.

To react to events as they arrive, write a script: `async for ev in client.run_agent_stream("helper", "...", headers=headers)` yields typed events (`RunContentEvent`, `ToolCallStartedEvent` with `ev.tool.tool_name`, `RunCompletedEvent`, `RunErrorEvent`). The client's stream methods do not set `background`, so a dropped connection still cancels the run.

## Background runs and polling

```bash
python3 scripts/agentos.py call POST /agents/helper/runs \
  --form message='Audit last month of tickets' --form stream=false --form background=true
# 202 {"run_id": "...", "session_id": "...", "status": "PENDING"}
python3 scripts/agentos.py call GET /agents/helper/runs/RUN_ID -q session_id=SESSION_ID
```

Poll every 1–2 s until the status is terminal: `COMPLETED`, `ERROR`, `CANCELLED` or `PAUSED`. A run can report `PENDING` while it is already executing (durable queue on a non-Postgres store), so wait for a terminal status, not for `RUNNING`. In a script:

```python
r = await client.run_agent("helper", "Audit last month of tickets", background=True, headers=headers)
while True:
    run = await client.get_session_run(r.session_id, r.run_id, headers=headers)
    if str(run.status) not in ("PENDING", "RUNNING"):
        break
    await asyncio.sleep(1.5)
```

`GET /sessions/{session_id}/runs/{run_id}` returns the same record without needing the agent id.

The server limits concurrent background runs (32 by default on agno 3.x). With the durable queue enabled, a full queue answers 429, and you can pass `-H 'Idempotency-Key: <unique>'` so a retried submission does not start a second run. `GET /queue/stats` and `GET /queue/jobs` show the queue ([../docs/api/queue.md](../docs/api/queue.md)).

## Reconnecting a dropped stream

This works only for runs started with `stream=true` and `background=true`. Remember the last `event_index` you received, then:

```bash
python3 scripts/agentos.py call POST /agents/helper/runs/RUN_ID/resume \
  --form last_event_index=41 --form session_id=SESSION_ID
```

The first frame is a synthetic `replay` event that reports how many events were missed. The missed events follow, then live events if the run is still going. Leave out `last_event_index` to replay everything. A resume in the first second or two after the start can answer "not found in buffer or database"; retry after a short wait. On a multi-replica deployment, resume works only when the server has a Redis queue configured. `AgentOSClient` has no resume method; use `httpx` with the helper's headers.

## Cancel

```bash
python3 scripts/agentos.py call POST /agents/helper/runs/RUN_ID/cancel -q session_id=SESSION_ID
```

The response is always `{}` with 200, even for a finished or unknown run, because the server only records the intent. Cancellation is cooperative, and a tool call that is already running may finish. Poll the run until it reads `CANCELLED`.

There is no route that lists every running run on the server. Use `GET /agents/{id}/runs?session_id=S&status=RUNNING` per session, or `GET /queue/jobs?status=running` when the durable queue is on.

## Human in the loop: continue a paused run

A tool marked `requires_confirmation`, `requires_user_input` or `external_execution` pauses the run. The response (or the `RunPaused` event) has `"status": "PAUSED"` and the pending tool calls.

Ask the user before you confirm or reject a tool call. Show them `tool_name` and `tool_args`. Do not auto-confirm unless the user asked for that.

Agents send back the whole `tools` array from the paused run, edited:

| Pause reason | Set on the tool entry |
|---|---|
| `requires_confirmation` | `confirmed: true` or `false`, optionally `confirmation_note` |
| `requires_user_input` | `value` on each entry of `user_input_schema` |
| `external_execution_required` | `result`: the output of running the tool yourself |

```bash
python3 scripts/agentos.py call POST /agents/helper/runs --form message='Restart the billing service' \
  --form stream=false --form session_id=ops-1 > paused.json
jq '{status, run_id, pending: [.tools[] | select(.requires_confirmation) | {tool_name, tool_args}]}' paused.json
# after the user approves:
jq -c '[.tools[] | if .requires_confirmation then .confirmed = true else . end]' paused.json > tools.json
python3 scripts/agentos.py call POST "/agents/helper/runs/$(jq -r .run_id paused.json)/continue" \
  --form "tools=$(cat tools.json)" --form session_id=ops-1 --form stream=false
```

- `session_id` is required on continue (400 without it). Take it from the first response and send it on every continue: a run can pause more than once.
- Pass the tools as a form value, as above. `--form tools=@tools.json` would upload a file instead.
- Teams send `requirements`, not `tools`: the `requirements` array from the paused team run, resolved. Each entry holds a `tool_execution`. Set the resolution on both levels: `confirmation` on the requirement and `confirmed` on its `tool_execution`; `user_input_schema[].value` in both copies; `external_execution_result` on the requirement and `result` on its `tool_execution`.
- Workflows send `step_requirements`, taken from the paused run. Set `confirmed: true` for `requires_confirmation` or `requires_output_review` steps; for `requires_user_input` steps, fill `user_input` and `user_input_schema[].value`. Workflow continue answers 409 unless the run is `PAUSED`.
- A continue answers 403 while an admin approval is pending, and 409 when another continuation is already running. For approvals, see [approvals.md](approvals.md).
- Body fields change between agno versions; check `api show continue_team_run` on the live instance before scripting against it.

## Other uses of continue

For agents and teams, the same `/continue` route also handles:

- A follow-up on a `COMPLETED` run: `--form input='Now shorten it'`.
- Retrying a `RUNNING` or `ERROR` run with no open requirements: it resumes from the last persisted state.
- Regenerating the last answer: `--form regenerate=true`, optionally with `additional_instructions`. The original run is kept and marked `REGENERATED`.
- Time travel: `GET .../runs/{run_id}/checkpoints?session_id=S` lists message boundaries. Continue with `continue_from=<message_index>`, and add `fork=true` to keep the original run untouched. The fork becomes a new run in the same session.

`POST /agents/{id}/sessions/{session_id}/fork` is different: it copies the whole session into a new `session_id`. Teams have the same route; workflows have neither checkpoints nor fork.

## What AgentOSClient covers

It covers run, stream, continue and cancel for agents, teams and workflows; sessions; memories; evals; knowledge; traces; and metrics. For `/resume`, checkpoints, session fork, the extra continue options (`input`, `continue_from`, `fork`, `regenerate`), and `GET /{kind}/{id}/runs[/{run_id}]`, use `httpx` with the helper's headers. `continue_agent_run` takes `tools` as a list of `ToolExecution` objects, not dicts.
