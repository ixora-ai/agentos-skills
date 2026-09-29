# Schedules

Route details: [../docs/api/schedules.md](../docs/api/schedules.md).

A schedule is a cron expression plus an AgentOS request that the server sends to itself. The routes exist when the AgentOS has a `db`. Schedules fire only when it was also built with `scheduler=True`.

- 503 "Scheduler is not running" on trigger: the scheduler is off.
- 503 naming `croniter` or `pytz`: the server lacks the `agno[scheduler]` extra.
- A scheduler on any port other than 7777 needs `scheduler_base_url` set to its own URL. Without it, every scheduled call goes to `127.0.0.1:7777` and fails. When schedule runs fail with connection errors, check this in the instance's `source`.

## Create

```bash
python3 scripts/agentos.py call POST /schedules --data '{
  "name": "weekday-ticket-digest",
  "cron_expr": "0 8 * * 1-5",
  "timezone": "Europe/Berlin",
  "endpoint": "/agents/helper/runs",
  "payload": {"message": "Summarize tickets opened since yesterday"},
  "timeout_seconds": 600
}'
```

- `endpoint` is a path that starts with `/`. A full URL is rejected.
- `name` starts with a letter or digit, and may contain letters, digits, spaces, `.`, `_` and `-`.
- `timezone` is an IANA name and defaults to UTC. An invalid cron expression or timezone gives 422.
- For run endpoints (`/agents|teams|workflows/{id}/runs`), write `payload` as a JSON object. The scheduler sends it as form fields with `stream=false` and `background=true`, then polls the run. For other endpoints, it sends `payload` as the JSON body. Only an admin credential can schedule a non-run endpoint (403 otherwise).
- A `user_id` in the payload is replaced by the schedule's owner, meaning whoever created it.
- Creating a schedule whose target component is archived, or exists only as a draft, gives 409.
- `method` defaults to POST. `max_retries` and `retry_delay_seconds` control retries after a failure.

## Test before relying on it

`POST /schedules/{id}/trigger` fires the schedule once, right now, and **blocks** until the run finishes (tens of seconds for a model run). It answers 409 when the schedule is disabled, so test while it is enabled:

```bash
python3 scripts/agentos.py call POST /schedules/SCHEDULE_ID/trigger --timeout 900
```

Check `status` and `error` in the result. If it failed, disable the schedule before the next cron tick, then fix it with `PATCH`.

## Change, pause, remove

- `PATCH /schedules/{id}` changes only the fields you send.
- `POST /schedules/{id}/disable` pauses a schedule and `POST /schedules/{id}/enable` resumes it. Prefer disabling to deleting.
- `DELETE /schedules/{id}` is permanent. Confirm with the user first.
- `GET /schedules -q enabled=true` lists active schedules. The response shows `next_run_at` and, for a schedule the server turned off, `disabled_reason`.

## Run history

```bash
python3 scripts/agentos.py call GET /schedules/SCHEDULE_ID/runs -q limit=10
```

Each schedule run has:

- `id`: the schedule-run id
- `attempt`, `status` and `status_code` of the request it sent, plus `error`
- `triggered_at` and `completed_at` in epoch seconds
- `run_id` and `session_id` of the component run it started

The schedule-run `id` is not the component `run_id`. To see what the agent did, use `run_id` and `session_id` with the routes in [debugging.md](debugging.md).
