# Knowledge

Route details: [../docs/api/knowledge.md](../docs/api/knowledge.md).

Knowledge holds documents that agents search, and it is shared across users. For facts about one user, use memories ([memories.md](memories.md)).

## Pick the knowledge base first

```bash
python3 scripts/agentos.py call GET /config | jq '.knowledge.knowledge_instances[] | {id, name, db_id, table}'
```

- With one knowledge base, leave out every selector.
- With several, pass `knowledge_id` on every call. Without it the server answers 400 and lists the valid ids. The id is a generated hash, so copy it from `/config`; do not build it yourself.
- On content routes, `knowledge_id` is a **query** parameter (`-q knowledge_id=...`). On `POST /knowledge/search` it goes in the **JSON body**.
- When knowledge routes answer 503 "No knowledge base is available", the server has no `Knowledge` with a contents database registered.

## Upload, then wait for ingestion

Uploads are multipart forms and are processed asynchronously. Give exactly one of `file`, `url` or `text_content`:

```bash
python3 scripts/agentos.py call POST /knowledge/content -q knowledge_id=KB_ID \
  --form file=@runbook.pdf --form name='Ops runbook' --form 'metadata={"team": "ops"}'
python3 scripts/agentos.py call POST /knowledge/content --form url=https://docs.acmedev.example/faq --form name=FAQ
python3 scripts/agentos.py call POST /knowledge/content --form text_content='Support hours are 8-18 CET.' --form name=hours
```

The response is 202 `{"id": "...", "status": "processing"}`. Poll until the status is final:

```bash
python3 scripts/agentos.py call GET /knowledge/content/CONTENT_ID/status -q knowledge_id=KB_ID
```

The status is one of `processing`, `completed`, `partial` (some chunks failed, and the content is searchable but incomplete) or `failed`. Read `status_message` for the reason. For example, `No vector database configured` means the knowledge base has no vector store, so uploads can never be searched.

`GET /knowledge/config` lists the readers, chunkers and vector dbs of a knowledge base. Pass `reader_id`, `chunker`, `chunk_size` and `chunk_overlap` on the upload to override the defaults.

## Search

```bash
python3 scripts/agentos.py call POST /knowledge/search \
  --data '{"query": "how do I rotate the api key", "knowledge_id": "KB_ID", "search_type": "hybrid", "max_results": 5}'
```

Pick `search_type` by the query:

- `vector`: paraphrased questions.
- `keyword`: identifiers, error codes and proper nouns.
- `hybrid`: a good general default, and the slowest.

`filters` matches the `metadata` you set on upload.

When an upload reports `completed` but search finds nothing, check `GET /knowledge/config`. There must be a reader for the file type and a vector db, and the metadata filters must match what you uploaded.

## Manage content

- `GET /knowledge/content` lists content rows (paginated). For a crawled site, `parent_id` lists its per-page rows.
- `PATCH /knowledge/content/{id}` is a form, like the upload. It changes `name`, `description`, `metadata` and `reader_id`.
- `POST /knowledge/content/{id}/refresh` re-ingests one item (agno 3.x).
- `DELETE /knowledge/content/{id}` removes one item.
- `DELETE /knowledge/content` deletes **everything** in the knowledge base and cannot be undone. Confirm with the user, name the knowledge base, and prefer deleting single items.
- Remote sources such as S3, GCS, SharePoint and GitHub: `GET /knowledge/{knowledge_id}/sources` and `.../sources/{source_id}/files` show what is available, and `POST /knowledge/remote-content` (a form with `config_id` and `path`) ingests from them.
