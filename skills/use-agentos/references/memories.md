# Memories and learnings

Route details: [../docs/api/memory.md](../docs/api/memory.md), [../docs/api/learnings.md](../docs/api/learnings.md).

Memories are short facts about one user, such as "prefers short answers", that agents recall across sessions. Documents shared across users belong in knowledge ([knowledge.md](knowledge.md)). Memory routes need a database with a memory table. On a server with several databases, pass `db_id` (from `GET /config`).

## Read

```bash
python3 scripts/agentos.py call GET /memories -q user_id=devuser@acmedev -q limit=50
python3 scripts/agentos.py call GET /memories -q user_id=devuser@acmedev -q search_content=timezone
python3 scripts/agentos.py call GET /memory_topics -q user_id=devuser@acmedev     # bare array of strings
python3 scripts/agentos.py call GET /user_memory_stats                            # counts per user
```

`search_content` is a fuzzy text match. `topics` filters by topic, and `agent_id` or `team_id` filter by the component that wrote the memory.

## Write

```bash
python3 scripts/agentos.py call POST /memories \
  --data '{"memory": "Works in the Europe/Berlin timezone", "user_id": "devuser@acmedev", "topics": ["profile"]}'
python3 scripts/agentos.py call PATCH /memories/MEMORY_ID \
  --data '{"memory": "Works in the Europe/Lisbon timezone", "user_id": "devuser@acmedev", "topics": ["profile", "travel"]}'
```

- `memory` is 1–5000 characters.
- `PATCH` replaces both the text and the topic list. To add a topic, send the full list again, together with the current text.
- Pass `user_id` on `GET`, `PATCH` and `DELETE /memories/{id}`. It scopes the operation to that user.
- Under JWT user isolation, a non-admin caller's `user_id` is always their token's subject, whatever you send.

## Delete

`DELETE /memories/{id}` removes one memory. `DELETE /memories` with `{"memory_ids": [...], "user_id": "..."}` removes several. It works by id, not by filter: list the memories, show the user what will go, then delete.

## Optimize (rewrites memories)

`POST /optimize-memories` uses a model to merge a user's memories into fewer entries. On the server, `apply` defaults to `true`, so a bare call rewrites the memories immediately. Always preview first:

```bash
python3 scripts/agentos.py call POST /optimize-memories --data '{"user_id": "devuser@acmedev", "apply": false}'
```

Show the user the preview. Send `"apply": true` only after they agree. `model` takes `provider:model_id` when the default model is not suitable.

## Learnings

Learnings are what an agent's learning system stored: user profiles, user memories, session context and entity memory, keyed by `learning_type`.

- `GET /learnings` takes filters: `learning_type`, `user_id`, `agent_id`, `team_id`, `session_id`, `namespace`, `entity_id` and `entity_type`. `limit` defaults to 100.
- `GET /learnings/users` groups learnings by user.
- `POST /learnings` takes JSON `{"learning_type": "...", "content": {...}, ...}`. `content` is an object, not a string. The identity-keyed types (`user_profile`, `user_memory`, `session_context`, `entity_memory`) derive their id from the identity fields, so leaving one out (for example `user_id` for `user_profile`) gives 422.
- `PATCH /learnings/{id}` replaces `content` and `metadata`.
- A learning written through `POST /learnings` is not guaranteed to show up in the agent's own learning search when that search is knowledge-backed. Check with a run before you rely on it.
- `DELETE /learnings/users/{user_id}` removes **all** of that user's learnings, or one type with `learning_type`. Confirm with the user first.
- Passing `table` requires `db_id`.
