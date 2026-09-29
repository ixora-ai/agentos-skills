# Debugging: sessions, runs, traces and metrics

Route details: [../docs/api/sessions.md](../docs/api/sessions.md), [../docs/api/traces.md](../docs/api/traces.md), [../docs/api/metrics.md](../docs/api/metrics.md).

## Which record answers what

A session is a conversation. It holds runs, and each run can produce a trace, which is a tree of spans.

| Question | Call |
|---|---|
| What was said, and what is in the session state | `GET /sessions/{session_id}` (`chat_history`, `session_state`) |
| Which runs happened, and how each ended | `GET /sessions/{session_id}/runs` |
| What one run did: input, output, tool calls with arguments and results, tokens | `GET /sessions/{session_id}/runs/{run_id}` |
| Where the time went, and in what order the model and tools were called | `GET /traces/{trace_id}` |
| All failing traces | `GET /traces?status=ERROR` |
| Usage per session or per component | `GET /trace_session_stats?agent_id=...` |
| Daily counts of runs, sessions, users and tokens | `GET /metrics` |

The run record is the authority on whether a run failed. A trace can read `OK` for a run whose model call failed, because the run still returned. Read the run's `status` and `content`.

## The order that works

1. Find the session. The run response gives you the `session_id`. Otherwise list sessions: `call GET /sessions -q type=agent -q component_id=helper -q user_id=devuser@acmedev -q limit=5`. Leave out `type` to list every kind.
2. Read its runs: `call GET /sessions/SESSION_ID/runs`. Find the failing run by its `status` and `content`. For tool problems, look at `tools[]`, which lists each call's `tool_name`, `tool_args` and `result`.
3. Pull that run's trace for timings and nesting: `call GET /traces -q run_id=RUN_ID`, then `call GET /traces/TRACE_ID`.
4. For a team, narrow to one member: `call GET /traces -q session_id=SESSION_ID -q agent_id=<member-id>`. Member runs carry their own `agent_id` and a `parent_run_id`.
5. If the API cannot explain the failure, read the server's logs (the process console or `docker logs`). An instance's `source` shows how the server is started; see "From an API result to the code" in SKILL.md.

## Reading a trace

`GET /traces/{trace_id}` returns a summary (`status`, `duration`, `total_spans`, `error_count`, `input`, `output`, `error`) and a `tree`. Each node in the tree has:

- `type`: `AGENT`, `TEAM`, `WORKFLOW`, `LLM` or `TOOL`
- `name`, `status` (`OK` or `ERROR`), `error`
- `input` and `output` as strings
- `duration`: human-readable text such as `1.5s`, not a number
- `spans`: the child nodes
- `metadata`: extra span attributes

Tool spans are named after the tool. To diagnose a tool that was skipped, called twice or called with the wrong arguments, count them in the tree:

```bash
python3 scripts/agentos.py call GET /traces/TRACE_ID \
  | jq '[.. | objects | select(.type? == "TOOL") | .name] | group_by(.) | map({tool: .[0], calls: length})'
```

`GET /traces/{trace_id}?span_id=...` returns one span, and `?run_id=...` looks a trace up by its run.

## Trace gotchas

- Always filter `GET /traces`. Without a filter, the list is dominated by HTTP-instrumentation spans (`fastapi.dependencies`). Useful filters are `run_id`, `session_id`, `agent_id`, `team_id`, `workflow_id`, `user_id` and `status`.
- `start_time` and `end_time` are ISO 8601 with a timezone, for example `2026-09-29T00:00:00Z`.
- An empty trace list on a server that is running usually means tracing is off. It needs `AgentOS(tracing=True)` and OpenTelemetry installed; check the instance's `source`.
- For conditions that the query parameters cannot express, use `POST /traces/search`. It takes a filter expression tree, not a flat object:

  ```bash
  python3 scripts/agentos.py call POST /traces/search --data '{
    "filter": {"op": "AND", "conditions": [
      {"op": "EQ", "key": "agent_id", "value": "helper"},
      {"op": "GT", "key": "duration_ms", "value": 30000}]},
    "group_by": "run", "limit": 20}'
  ```

  Operators: `EQ NEQ GT GTE LT LTE IN CONTAINS STARTSWITH AND OR NOT`. `AND` and `OR` take `conditions`. `GET /traces/filter-schema` lists the fields this server accepts; filter on `duration_ms`, not `duration`.

## Sessions: edits and cleanup

- `PATCH /sessions/{id}` updates `session_name`, `session_state`, `metadata` or `summary`. `POST /sessions/{id}/rename` changes only the name.
- `GET /sessions/{id}` and the run routes detect the session type themselves. Pass `type` only if you get the wrong kind back.
- `DELETE /sessions` deletes by id. It takes two arrays of equal length: `{"session_ids": [...], "session_types": [...]}`. To clean up by a filter, list the sessions, show the ids to the user, and then delete. Deleting sessions also removes their runs; `delete_media=true` also removes offloaded media.

## Metrics

`GET /metrics?starting_date=2026-09-01&ending_date=2026-09-29` returns daily aggregates: run and session counts per component type, `users_count`, `token_metrics` and `model_metrics`. The aggregates are precomputed. When they look stale, call `POST /metrics/refresh?background=true` and poll `GET /metrics/refresh/status` (agno 3.x) before reading again.
