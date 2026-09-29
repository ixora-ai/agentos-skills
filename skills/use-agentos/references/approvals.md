# Approvals

Route details: [../docs/api/approvals.md](../docs/api/approvals.md). The routes exist when the AgentOS has a `db`.

## Two kinds of pause

| Pause | How it is resolved | Record in `/approvals` |
|---|---|---|
| Inline HITL: `requires_confirmation`, user input, external execution | The caller edits the paused tools and calls `/continue` ([runs.md](runs.md)) | none, or an `audit` record afterwards |
| Admin approval: a tool with `approval_type` `required` | An admin resolves the approval, then the caller calls `/continue` | a `required` record with status `pending` |

A `/continue` answers 403 while a `required` approval is still pending. `audit` records are written after an inline decision and never block anything.

## Resolve an admin approval

```bash
python3 scripts/agentos.py call GET /approvals -q status=pending -q run_id=RUN_ID
python3 scripts/agentos.py call GET /approvals/APPROVAL_ID          # tool_name, tool_args, source_type, ...
```

Show the user what the tool will do. Resolve it only on their decision:

```bash
python3 scripts/agentos.py call POST /approvals/APPROVAL_ID/resolve \
  --data '{"status": "approved", "resolved_by": "devuser@acmedev"}'      # or "rejected"
```

Then continue the run:

- **Agent:** send `session_id` and **no** `tools`. The server applies the resolution.
  ```bash
  python3 scripts/agentos.py call POST /agents/AGENT_ID/runs/RUN_ID/continue --form session_id=SESSION_ID --form stream=false
  ```
- **Team:** send the paused run's `requirements`, with `confirmation: true` on each requirement and `confirmed: true` on its `tool_execution`, for the tools you approved.

The approval id is also on the paused tool execution (`approval_id`), so you can skip the list call when you have the paused run.

## Other calls

- `GET /approvals` takes filters: `status` (`pending`, `approved`, `rejected`, `expired` or `cancelled`), `approval_type` (`required` or `audit`), `agent_id`, `team_id`, `workflow_id`, `user_id`, `schedule_id` and `run_id`. `limit` defaults to 100.
- `GET /approvals/count` returns the number pending, for a quick check.
- `GET /approvals/{id}/status` is a cheap poll while you wait for someone else to resolve an approval.
- `DELETE /approvals/{id}` removes the record. It does not resolve the run. Confirm with the user first.
- `resolve` needs the `approvals:write` scope, and listing needs `approvals:read`. A default service-account token has neither.
