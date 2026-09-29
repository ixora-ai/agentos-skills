# Components, registry and database admin

Route details: [../docs/api/components.md](../docs/api/components.md), [../docs/api/registry.md](../docs/api/registry.md), [../docs/api/database.md](../docs/api/database.md).

## Components: agents stored as data

Components are agent, team and workflow definitions stored in the AgentOS database, with versioned configs. They are what AgentOS Studio edits. Code-defined agents from the project source are not components. The routes need `AgentOS(db=...)` with a sync database; otherwise they answer 503.

Stored components also appear in `GET /agents`, `/teams` and `/workflows`, and run through the normal run routes. Pass `version=N` on a run to use a version other than the current one.

### The version model

- A component has numbered config versions. Each version has a `stage`, either `draft` or `published`, and one published version is `current`. Normal runs use the current version.
- A draft runs only when named with `version=N`, and only for its owner, an admin, or anyone on an open server. Others get 404, as if it did not exist.
- **Published versions cannot be changed.** `PATCH` and `DELETE` on `/configs/{version}` work only on drafts. To change a published component, post a new config version, check it, then publish it and make it current.
- A schedule fires the current published version, so a component that exists only as a draft cannot be scheduled (409).

### Recipes

Learn the config shape from an existing component before writing one. The `config` blob is the serialized agent, and its keys follow the agno version:

```bash
python3 scripts/agentos.py call GET /components -q component_type=agent
python3 scripts/agentos.py call GET /components/COMPONENT_ID/configs/current
```

Add a draft, test it, then promote it:

```bash
python3 scripts/agentos.py call POST /components/COMPONENT_ID/configs \
  --data '{"config": {...}, "stage": "draft", "set_current": false, "notes": "shorter instructions"}'
python3 scripts/agentos.py call POST /agents/COMPONENT_ID/runs --form message='smoke test' --form version=NEW_VERSION --form stream=false
python3 scripts/agentos.py call PATCH /components/COMPONENT_ID/configs/NEW_VERSION --data '{"stage": "published"}'
python3 scripts/agentos.py call POST /components/COMPONENT_ID/configs/NEW_VERSION/set-current
```

To roll back, call `set-current` on an earlier published version.

- `guard` on `PATCH` and `POST .../configs`, and `expected_current_version` on `DELETE`, are compare-and-set checks. Use them when someone else may be editing the same component.
- `DELETE /components/{id}` is a soft delete, and `POST /components/{id}/restore` undoes it (agno 3.x). `include_deleted=true` lists archived components. Confirm with the user before deleting anyway: runs and schedules against an archived component fail.

## Registry

`GET /registry` lists the code-defined building blocks that Studio can reference: tools, models, dbs, vector dbs, schemas, functions, agents, teams, workflows, knowledge bases and managers. Filter with `resource_type` and `name` (a partial match). Items carry `name`, `type`, an optional `id` and `metadata` such as `class_path`. The route needs `AgentOS(registry=...)`; otherwise it answers 503.

Use the registry to find valid names (a tool or model id) before you write a component config that references them.

## Database migrations

`POST /databases/{db_id}/migrate` and `POST /databases/all/migrate` (optional `target_version`) upgrade the schema of the AgentOS tables. They need `config:write`. Run one only when the user asks, for example after an agno upgrade whose release notes call for it. Some major-version migrations must run before the server takes traffic, which these routes cannot do. When in doubt, point the user to the agno release notes for their version. The `db_id` values come from `GET /config` → `databases`.

## Models

`GET /config` → `available_models` lists the models the server knows as `{id, provider}`. agno 3.x has no `/models` route; an app that adds one is extending the API.
