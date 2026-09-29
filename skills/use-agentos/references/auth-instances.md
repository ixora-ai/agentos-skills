# Instances, credentials and auth

Route details: [../docs/api/service-accounts.md](../docs/api/service-accounts.md), [../docs/api/core.md](../docs/api/core.md). The credential rules in SKILL.md apply throughout: never print a token, and pass one to the helper only through a pipe or the user's own terminal.

## What the server expects

`status` reports `auth_mode` from the open `GET /info` route:

| `auth_mode` | Accepted tokens | Notes |
|---|---|---|
| `none` | none needed | A service-account token is still checked if you send one. |
| `security_key` | the server's `OS_SECURITY_KEY`, or a service-account token | The key has full access. |
| `jwt` | a JWT from the user's identity provider, or a service-account token | Scopes come from the token's claims; see "JWT and user isolation" below. |

All of them are sent as `Authorization: Bearer <token>`. Service-account scopes are enforced in every mode, including `none`.

## Register an instance

```bash
# Open local dev server
python3 scripts/agentos.py instances add workbench --url http://localhost:7777 --source ~/acmedev/agentos-app

# Token you are about to mint: pipe it in (see below)
... | python3 scripts/agentos.py instances add staging --url https://agentos.acmedev.example --token-stdin

# Production or shared: read the token from a password manager on every call
python3 scripts/agentos.py instances add prod --url https://agentos.acmedev.example \
  --auth-cmd 'op read op://acmedev/agentos-prod/token'

# CI: read it from an environment variable at call time
python3 scripts/agentos.py instances add ci --url https://agentos.acmedev.example --auth-env AGENTOS_CI_TOKEN
```

- `--auth-cmd` works with any command that prints only the token: `op read ...` (1Password), `security find-generic-password -s agentos-prod -w` (macOS Keychain), `pass show agentos/prod`. It runs on every call, so a password manager may ask the user to unlock it. The helper refuses to run it when `config.toml` is writable by group or others.
- The first instance you add becomes the default. Change it with `instances default NAME`, or set `AGENTOS_INSTANCE=NAME` for one shell.
- `instances show NAME` reports the auth kind and, for `file` and `env`, whether a token is actually present. It never shows the token.
- `instances remove NAME` also deletes the stored token when no other instance uses it.

When the user already holds a token (for example a security key they copied from a secrets store), give them this command to run in their own terminal. It prompts without echo:

```bash
python3 <skill-dir>/scripts/agentos.py instances add staging --url https://agentos.acmedev.example --token-stdin
```

## Mint a service-account token

Minting needs an admin credential: the security key or an admin JWT. An open (`none`) server refuses to mint anything. Register the admin credential as its own instance, using `cmd` or `env` so the key stays where it already lives. Then pipe the new token straight into the instance that will use it:

```bash
python3 scripts/agentos.py --instance staging-admin call POST /service-accounts \
  --data '{"name": "claude-code", "expires_in_days": 30}' \
  | python3 scripts/agentos.py instances add staging --url https://agentos.acmedev.example --token-stdin
```

`--token-stdin` accepts the JSON response and takes its `token` field, so the token never reaches the terminal. The response is the only time the server returns the plaintext. If the pipe fails partway, revoke the account and mint again. The agno CLI's `agno tokens create claude-code --json | ... --token-stdin` does the same, but it reads the admin credential from `AGNO_ADMIN_TOKEN` or `OS_SECURITY_KEY` and will not prompt when piped, so leave that form to the user in their own terminal.

- `name` is a lowercase slug (`a-z`, `0-9`, `_`, `-`) and must be unique among active accounts. A duplicate gets 409.
- The default scopes are `agents:run`, `teams:run`, `workflows:run`, `sessions:read` and `config:read`. Passing `scopes` **replaces** that list rather than adding to it. Write each scope as `{"scope": "memories:read", "effect": "allow"}`.
- Any `write` or `delete` scope, `agent_os:admin`, or any `service_accounts:*` scope is privileged. It needs `"allow_privileged_scopes": true`; without it you get 400. Grant privileged scopes only when the user asks for them.
- A JWT caller cannot grant scopes it does not hold (403).
- Tokens expire after 90 days by default. `never_expires: true` must be set explicitly.

## Scopes

A scope is `resource:action`, or `resource:<id>:action` for one component (`agents:helper:run`, or `agents:*:run`). The resources are `config`, `registry`, `agents`, `teams`, `workflows`, `sessions`, `memories`, `learnings`, `knowledge`, `metrics`, `evals`, `traces`, `service_accounts`, `schedules`, `approvals` and `components`. Mappings that are easy to get wrong:

| Call | Needs |
|---|---|
| `GET /agents` (list) | `agents:read`, which the default scopes lack. `GET /config` works with `config:read`. |
| Run, continue, cancel | `<kind>:run` |
| `POST /knowledge/search` | `knowledge:read` |
| `POST /eval-runs` | `evals:write` (privileged) |
| `POST /approvals/{id}/resolve` | `approvals:write` (privileged) |
| Database migrations | `config:write` (privileged) |

A 403 body names the missing scope: `Insufficient permissions. Required scope(s): memories:read`.

## Rotate and revoke

- To rotate, mint the replacement under a new name, pipe it into `instances add NAME ... --token-stdin --force`, check it with `status`, then revoke the old account.
- `GET /service-accounts` lists accounts with their display prefix and expiry, never the token. `DELETE /service-accounts/{id}` revokes one. Revocation can take up to 30 s to reach every worker.

## JWT and user isolation

With `AuthorizationConfig(user_isolation=True)`, a non-admin caller's `user_id` is always the token's `sub`. A `user_id` you send is ignored or rejected, and such callers must send `session_id` on cancel, continue and resume. The AgentOS verifies JWTs but does not issue them. They come from the user's identity provider, so store them with `cmd` (or `file` for a short-lived dev token).

## Auth failures (exit code 4)

Match on the status code, not the message: the server's wording depends on `auth_mode`. The body is `{"detail": "<message>"}`.

| Message | Cause | Fix |
|---|---|---|
| 401 `Authorization header required` (security key), `Authorization header missing` (JWT) | No token was sent | Add auth to the instance |
| 401 `Invalid authentication token`; on JWT also `Invalid token: ...`, `Token has expired`, `Invalid token audience ...` | Wrong or expired token, or a token from another server | Mint or fetch a new one, then `instances add ... --force` |
| 403 `Insufficient permissions ...` | The token lacks a scope | Use a token with that scope, or a route it can reach (`/config`) |
| `refusing to send a token ... over plaintext HTTP` | An `http://` URL to a non-loopback host | Use `https://`. Pass `--allow-http` only if the user confirms a trusted private network. |
| `... has permissions ...; refusing to use it` | The `credentials` file is readable by others | Run the `chmod` in the hint. Do not read the file. |
| `... which is not set` / `Auth cmd ... exited` | The env var is missing, or the command failed or is locked | Ask the user to export it or unlock the password manager |
