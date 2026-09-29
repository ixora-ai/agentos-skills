# Evals

Route details: [../docs/api/evals.md](../docs/api/evals.md).

`POST /eval-runs` runs the agent or team and scores the result in the same request. It is **synchronous**: an eval judged by a model takes 30–120 s, and more with `num_iterations`. Give `call` a long timeout, and run batches from a script.

## Pick the type

Every eval needs `eval_type`, `input`, and exactly one of `agent_id` or `team_id`.

| `eval_type` | Checks | Also send |
|---|---|---|
| `accuracy` | The output against a reference answer, scored 1–10 by a judge model | `expected_output` |
| `agent_as_judge` | The output against your criteria, judged by a model | `criteria`; optionally `scoring_strategy` (`binary` by default, or `numeric` with `threshold`, default 7) |
| `reliability` | Which tools were called | `expected_tool_calls` (a JSON array of tool names); optionally `allow_additional_tool_calls`, `expected_tool_call_arguments` |
| `performance` | Run time and memory | optionally `warmup_runs`, `num_iterations` |

```bash
python3 scripts/agentos.py --timeout 600 call POST /eval-runs --data '{
  "eval_type": "reliability", "agent_id": "helper", "name": "lookup uses search",
  "input": "What is the status of ticket ACME-42?",
  "expected_tool_calls": ["search_tickets"]}'
```

## Which model judges

- `accuracy` and `agent_as_judge` use an OpenAI judge model by default, whatever model the agent itself uses. The server then needs an OpenAI key, or the eval fails.
- Sending `model_id` together with `model_provider` runs the agent on that model for this eval, and the agent's configured model becomes the judge. Use this to compare models. Take valid ids from `GET /config` → `available_models`.

## Read the score

The response's `eval_data` is the result object for the type:

| Type | Where the verdict is |
|---|---|
| `accuracy` | `results[].score` and `.reason`, plus `avg_score`, `min_score`, `max_score`. There is no pass/fail field, so compare `avg_score` with your own bar. |
| `agent_as_judge` | `results[].passed`, `.score` and `.reason`, plus `pass_rate` |
| `reliability` | `eval_status` (`PASSED` or `FAILED`), `passed_tool_calls`, `failed_tool_calls`, `missing_tool_calls`, `additional_tool_calls` |
| `performance` | `avg_run_time`, `min_run_time`, `max_run_time` and the memory figures |

Judge scores vary from run to run. Before you call something a regression, run it again or use `num_iterations`.

## Batches

Use a script. `AgentOSClient.run_eval(...)` covers `accuracy`, `reliability` and `performance`. It has no parameters for `criteria` or `warmup_runs`, so post `agent_as_judge` evals with `httpx`, using the script's base URL and headers:

```python
async with httpx.AsyncClient(base_url=BASE_URL, headers=HEADERS, timeout=600) as http:
    for case in cases:
        r = await http.post("/eval-runs", json={"eval_type": "agent_as_judge", "agent_id": "helper",
                                                "input": case["input"], "criteria": case["criteria"]})
        r.raise_for_status()
        print(case["input"][:40], r.json()["eval_data"]["pass_rate"])
```

## Manage past evals

- `GET /eval-runs` takes filters: `agent_id`, `team_id`, `workflow_id`, `model_id`, `type` (`agent`, `team` or `workflow`) and `eval_types` (a comma list).
- `PATCH /eval-runs/{id}` with `{"name": "..."}` renames an eval.
- `DELETE /eval-runs` with `{"eval_run_ids": [...]}` deletes by id. Confirm with the user first.
