#!/usr/bin/env python3
# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""agentos.py: operate any Agno AgentOS over its HTTP API.

Stdlib only (Python 3.11+). Run as `python3 scripts/agentos.py ...` or `uv run scripts/agentos.py ...`.
"""

from __future__ import annotations

import argparse
import getpass
import hashlib
import ipaddress
import json
import mimetypes
import os
import re
import shlex
import stat
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from http.client import HTTPException
from pathlib import Path

import tomllib

# Exit codes (also listed in --help).
OK, HTTP_ERROR, USAGE, NOT_FOUND, AUTH, UNREACHABLE, SERVER_ERROR = 0, 1, 2, 3, 4, 5, 6

NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]*$")
METHODS = ("get", "post", "put", "patch", "delete")


class AgentOSError(Exception):
    def __init__(self, message: str, code: int = USAGE, hint: str | None = None):
        super().__init__(message)
        self.code, self.hint = code, hint


# --------------------------------------------------------------------------- config files


def config_dir() -> Path:
    if os.environ.get("AGENTOS_CONFIG_DIR"):
        return Path(os.environ["AGENTOS_CONFIG_DIR"])
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.join(os.path.expanduser("~"), ".config")
    return Path(base) / "agentos"


def cache_dir() -> Path:
    base = os.environ.get("XDG_CACHE_HOME") or os.path.join(os.path.expanduser("~"), ".cache")
    return Path(base) / "agentos" / "openapi"


def config_path() -> Path:
    return config_dir() / "config.toml"


def credentials_path() -> Path:
    return config_dir() / "credentials"


def load_config() -> dict:
    p = config_path()
    if not p.exists():
        return {"default": None, "instances": {}}
    try:
        data = tomllib.loads(p.read_text(encoding="utf-8"))
    except (tomllib.TOMLDecodeError, UnicodeDecodeError) as e:
        raise AgentOSError(f"{p} is not valid TOML: {e}")
    return {"default": data.get("default"), "instances": data.get("instances", {})}


def _key(s: str) -> str:
    return s if re.match(r"^[A-Za-z0-9_-]+$", s) else _q(s)


def _q(s: str) -> str:
    # A JSON string is a valid TOML basic string for our purposes (same escapes, \uXXXX).
    # TOML also forbids a raw DEL, which json.dumps leaves alone.
    return json.dumps(str(s), ensure_ascii=False).replace("\x7f", "\\u007f")


def _write_private(path: Path, text: str, mode: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")  # O_EXCL, 0600
    try:
        os.fchmod(fd, mode)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def save_config(cfg: dict) -> None:
    lines = ["# AgentOS instances for agentos.py. Hand-editable; rewritten by `agentos.py instances`.", ""]
    if cfg.get("default"):
        lines += [f"default = {_q(cfg['default'])}", ""]
    for name, inst in cfg["instances"].items():
        lines.append(f"[instances.{_key(name)}]")
        lines.append(f"url = {_q(inst['url'])}")
        if inst.get("source"):
            lines.append(f"source = {_q(inst['source'])}")
        auth = inst.get("auth")
        if auth:
            (kind, value), = auth.items()
            lines.append(f"auth = {{ {kind} = {_q(value)} }}")
        lines.append("")
    _write_private(config_path(), "\n".join(lines), 0o644)


def _check_private(path: Path) -> None:
    mode = path.stat().st_mode
    if mode & 0o077:
        raise AgentOSError(
            f"{path} has permissions {stat.filemode(mode)}; refusing to use it.",
            AUTH,
            f"Run: chmod 600 {path}",
        )


def load_credentials() -> dict:
    p = credentials_path()
    if not p.exists():
        return {}
    _check_private(p)
    try:
        return tomllib.loads(p.read_text(encoding="utf-8"))
    except (tomllib.TOMLDecodeError, UnicodeDecodeError):
        raise AgentOSError(f"{p} is not valid TOML.", AUTH)  # no detail: it would quote file content


def save_credentials(creds: dict) -> None:
    p = credentials_path()
    if p.exists():
        _check_private(p)
    body = "".join(f"{_key(k)} = {_q(v)}\n" for k, v in creds.items())
    _write_private(p, "# Tokens for agentos.py. Keep this file 0600.\n" + body, 0o600)


# --------------------------------------------------------------------------- resolution


def is_loopback(host: str | None) -> bool:
    if not host:
        return False
    if host.lower() == "localhost":
        return True
    try:
        ip = ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        return False
    return ip.is_loopback or ip.is_unspecified


def _token(name: str, auth: dict) -> str:
    kind, ref = next(iter(auth.items()))
    if kind == "file":
        token = load_credentials().get(ref)
        if not token:
            raise AgentOSError(
                f"No token stored under '{ref}' in {credentials_path()}.",
                AUTH,
                f"Add one: <mint command> | agentos.py instances add {name} --url <url> --token-stdin --force",
            )
    elif kind == "env":
        token = os.environ.get(ref)
        if not token:
            raise AgentOSError(f"Instance '{name}' reads its token from ${ref}, which is not set.", AUTH)
    elif kind == "cmd":
        # shell=True is deliberate: the command was written by the user in their own config
        # (e.g. `op read op://...`, `security find-generic-password -w ...`). Refuse it when the
        # config file is writable by anyone else, since that would let them run code as you.
        for p in (config_path(), config_dir()):
            st = p.stat()
            if st.st_mode & 0o022 or (hasattr(os, "getuid") and st.st_uid != os.getuid()):
                raise AgentOSError(f"{p} is writable by others or not owned by you; refusing to run its auth cmd.",
                                   AUTH, f"Run: chmod go-w {p} (and check its owner)")
        try:
            r = subprocess.run(ref, shell=True, capture_output=True, text=True, timeout=60, check=False)
        except subprocess.TimeoutExpired:
            raise AgentOSError(f"Auth cmd for '{name}' timed out after 60s.", AUTH)
        if r.returncode != 0:
            err = (r.stderr.strip().splitlines() or [""])[0][:200]
            raise AgentOSError(f"Auth cmd for '{name}' exited {r.returncode}. {err}".strip(), AUTH)
        token = r.stdout
        if not token.strip():
            raise AgentOSError(f"Auth cmd for '{name}' printed nothing.", AUTH)
    else:
        raise AgentOSError(f"Instance '{name}' has unknown auth kind '{kind}' (use file, env or cmd).")
    token = token.strip()
    if not _usable_token(token):
        # Never quote the value: it may be the token, or a multi-line secret dump.
        raise AgentOSError(f"The {kind} token for '{name}' contains whitespace or control characters.", AUTH,
                           "It must be exactly one token. For cmd, print only the token (e.g. `op read`, not `op item get`).")
    return token


def _usable_token(token: str) -> bool:
    return bool(token) and not any(c.isspace() or not c.isprintable() for c in token)


def resolve_instance(instance: str | None = None) -> dict:
    """Pick a configured instance. Returns {name, url, source, auth, via} without touching the token."""
    cfg = load_config()
    insts = cfg["instances"]
    via = "--instance"
    if not instance and os.environ.get("AGENTOS_INSTANCE"):
        instance, via = os.environ["AGENTOS_INSTANCE"], "AGENTOS_INSTANCE"
    if not instance and cfg["default"]:
        instance, via = cfg["default"], "default"
    if not instance and len(insts) == 1:
        instance, via = next(iter(insts)), "only instance"
    if instance:
        if instance not in insts:
            raise AgentOSError(f"Unknown instance '{instance}' (from {via}).", NOT_FOUND,
                               "Known: " + (", ".join(insts) or "none") + ". Add one with `instances add`.")
        inst = insts[instance]
        if "url" not in inst:
            raise AgentOSError(f"Instance '{instance}' in {config_path()} has no url.")
        return {"name": instance, "url": inst["url"].rstrip("/"), "source": inst.get("source"),
                "auth": inst.get("auth"), "via": via}
    if insts:
        raise AgentOSError("Several instances are configured and none is the default.", USAGE,
                           "Pick one with --instance NAME, or set one: instances default NAME. Known: " + ", ".join(insts))
    raise AgentOSError("No AgentOS instance is configured.", USAGE, "Add one: agentos.py instances add NAME --url URL")


def auth_headers(inst: dict, allow_http: bool = False) -> dict:
    if not inst.get("auth"):
        return {}
    parts = urllib.parse.urlsplit(inst["url"])
    if parts.scheme != "https" and not is_loopback(parts.hostname) and not allow_http:
        raise AgentOSError(f"Refusing to send a token to {inst['url']} over plaintext HTTP.", AUTH,
                           "Use an https:// URL, or pass --allow-http on a trusted private network.")
    return {"Authorization": "Bearer " + _token(inst["name"], inst["auth"])}


# --------------------------------------------------------------------------- HTTP


class _SameOriginRedirect(urllib.request.HTTPRedirectHandler):
    """Follow redirects only within the same origin, so the bearer header never leaves it."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        a, b = urllib.parse.urlsplit(req.full_url), urllib.parse.urlsplit(newurl)
        if (a.scheme, a.netloc) != (b.scheme, b.netloc):
            return None
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_opener = urllib.request.build_opener(_SameOriginRedirect)
# No proxy: for loopback targets, and for any plain-http request that carries a token (an
# http proxy would see it in cleartext). https through a proxy is a CONNECT tunnel, so it is fine.
_direct = urllib.request.build_opener(_SameOriginRedirect, urllib.request.ProxyHandler({}))


def http(method: str, url: str, headers: dict, body: bytes | None = None, timeout: float = 30):
    """Returns the open response (caller closes). HTTP errors come back as responses too."""
    parts = urllib.parse.urlsplit(url)
    direct = is_loopback(parts.hostname) or (parts.scheme == "http" and "Authorization" in headers)
    try:
        req = urllib.request.Request(url, data=body, method=method.upper(), headers=headers)
        return (_direct if direct else _opener).open(req, timeout=timeout)
    except urllib.error.HTTPError as e:
        return e
    except (urllib.error.URLError, OSError) as e:
        reason = getattr(e, "reason", e)
        raise AgentOSError(f"Cannot reach {url}: {reason}", UNREACHABLE)
    except (ValueError, HTTPException) as e:
        # The message can quote a header value, i.e. the token: report only the type.
        raise AgentOSError(f"Invalid request to {url} ({type(e).__name__}); check the URL and headers.", USAGE)


def get_json(inst: dict, path: str, headers: dict, timeout: float = 30):
    with http("GET", inst["url"] + path, headers, timeout=timeout) as r:
        raw = r.read()
        status = r.status
    if status >= 300:
        raise AgentOSError(f"GET {path} -> HTTP {status}: {raw[:300].decode(errors='replace')}", _code_for(status))
    try:
        return json.loads(raw)
    except ValueError:
        raise AgentOSError(f"GET {inst['url']}{path} returned non-JSON; this is probably not an AgentOS.", NOT_FOUND)


SPEC_TTL = 600  # seconds; only for servers whose /health has no instantiated_at


def load_spec(inst: dict, headers: dict, timeout: float = 30, refresh: bool = False) -> dict:
    """The instance's /openapi.json, cached until the server restarts.

    AgentOS builds its routes at startup, so the spec only changes on a restart, which
    /health reports as a new instantiated_at. One ~60-byte request replaces the full download.
    """
    with http("GET", inst["url"] + "/health", {}, timeout=min(timeout, 10)) as r:
        raw, status = r.read(), r.status
    started = None
    if status == 200:
        try:
            started = json.loads(raw).get("instantiated_at")
        except (ValueError, AttributeError):
            pass
    path = cache_dir() / (hashlib.sha256(inst["url"].encode()).hexdigest()[:16] + ".json")
    if not refresh:
        try:
            cached = json.loads(path.read_text(encoding="utf-8"))
            fresh = (cached["instantiated_at"] == started if started
                     else time.time() - cached["fetched_at"] < SPEC_TTL)
            if cached["url"] == inst["url"] and fresh:
                return cached["spec"]
        except (OSError, ValueError, KeyError, TypeError):
            pass
    spec = get_json(inst, "/openapi.json", headers, timeout=timeout)
    try:
        _write_private(path, json.dumps({"url": inst["url"], "instantiated_at": started,
                                         "fetched_at": time.time(), "spec": spec}), 0o600)
    except OSError:
        pass  # an unwritable cache only costs the re-download
    return spec


def _code_for(status: int) -> int:
    if status < 300:
        return OK
    if status < 400:
        return HTTP_ERROR  # a redirect we refused to follow (another origin or scheme)
    if status in (401, 403):
        return AUTH
    if status == 404:
        return NOT_FOUND
    return SERVER_ERROR if status >= 500 else HTTP_ERROR


def _multipart(fields: list[tuple[str, str]]) -> tuple[bytes, str]:
    boundary = "agentos-" + uuid.uuid4().hex
    out = bytearray()
    for k, v in fields:
        out += f"--{boundary}\r\n".encode()
        if v.startswith("@"):
            p = Path(v[1:]).expanduser()
            if not p.is_file():
                raise AgentOSError(f"--form {k}=@{p}: file not found.")
            ctype = mimetypes.guess_type(p.name)[0] or "application/octet-stream"
            out += f'Content-Disposition: form-data; name="{k}"; filename="{p.name}"\r\nContent-Type: {ctype}\r\n\r\n'.encode()
            out += p.read_bytes()
        else:
            out += f'Content-Disposition: form-data; name="{k}"\r\n\r\n{v}'.encode()
        out += b"\r\n"
    out += f"--{boundary}--\r\n".encode()
    return bytes(out), f"multipart/form-data; boundary={boundary}"


def _kv(items: list[str] | None, flag: str) -> list[tuple[str, str]]:
    pairs = []
    for item in items or []:
        if "=" not in item:
            raise AgentOSError(f"{flag} expects key=value, got '{item}'.")
        k, v = item.split("=", 1)
        pairs.append((k, v))
    return pairs


# --------------------------------------------------------------------------- OpenAPI


def deref(node, spec: dict, hops: int = 0, seen: tuple = ()):
    """Inline #/components/schemas refs. Cycles and chains deeper than 6 hops become '<Name>'."""
    if isinstance(node, list):
        return [deref(x, spec, hops, seen) for x in node]
    if not isinstance(node, dict):
        return node
    ref = node.get("$ref")
    if isinstance(ref, str) and ref.startswith("#/"):
        name = ref.rsplit("/", 1)[-1]
        if name in seen or hops >= 6:
            return {"$ref_name": name}
        target = spec
        for part in ref[2:].split("/"):
            target = target.get(part, {}) if isinstance(target, dict) else {}
        out = deref(target, spec, hops + 1, seen + (name,))
        if isinstance(out, dict):
            out = {"$ref_name": name, **out}
        return out
    return {k: deref(v, spec, hops, seen) for k, v in node.items()}


def type_of(s: dict) -> str:
    if not isinstance(s, dict) or not s:
        return "any"
    if "anyOf" in s or "oneOf" in s:
        opts = [o for o in s.get("anyOf", s.get("oneOf", [])) if o.get("type") != "null"]
        t = " | ".join(dict.fromkeys(type_of(o) for o in opts)) or "null"
        return t
    if "enum" in s:
        return " | ".join(json.dumps(e) for e in s["enum"])
    t = s.get("type")
    if t == "array":
        return f"array[{type_of(s.get('items', {}))}]"
    if (t == "string" and s.get("format") in ("binary", "base64")) or s.get("contentMediaType"):
        return "file"
    if t:
        return t
    if "properties" in s or "$ref_name" in s:
        return s.get("$ref_name") or "object"
    return "any"


def _first_line(text: str | None) -> str:
    return (text or "").strip().split("\n\n")[0].replace("\n", " ")


def operations(spec: dict) -> list[dict]:
    rows = []
    for path, item in spec.get("paths", {}).items():
        for method in METHODS:
            op = item.get(method)
            if op is not None:
                rows.append({"method": method.upper(), "path": path, "operation_id": op.get("operationId"),
                             "tag": (op.get("tags") or ["untagged"])[0], "summary": op.get("summary", ""),
                             "disabled": str(op.get("operationId", "")).startswith("disabled_")})
    return rows


def find_operation(spec: dict, key: str, method: str | None = None) -> dict:
    ops = operations(spec)
    m = re.match(r"^(GET|POST|PUT|PATCH|DELETE)\s+(/\S*)$", key.strip(), re.IGNORECASE)
    if m:
        method, key = m.group(1), m.group(2)
    if key.startswith("/"):
        hits = [o for o in ops if o["path"] == key]
    else:
        hits = [o for o in ops if o["operation_id"] == key]
    if method:
        hits = [o for o in hits if o["method"] == method.upper()]
    if not hits:
        raise AgentOSError(f"No operation matches '{key}'" + (f" with method {method.upper()}" if method else "") + ".",
                           NOT_FOUND, "List candidates with: api list --tag <Tag>")
    if len(hits) > 1:
        raise AgentOSError(f"'{key}' matches {len(hits)} operations: "
                           + "; ".join(f"{o['method']} {o['path']}" for o in hits) + ".",
                           USAGE, "Disambiguate with 'METHOD /path' or --method.")
    return hits[0]


def describe(spec: dict, row: dict, base_url: str = "$AGENTOS_URL", with_auth: bool | None = None) -> dict:
    """Everything needed to call one operation. with_auth=None: follow the op's own security."""
    op = spec["paths"][row["path"]][row["method"].lower()]
    params = []
    for p in deref(op.get("parameters", []), spec):
        s = p.get("schema", {})
        params.append({"name": p["name"], "in": p["in"], "type": type_of(s), "required": bool(p.get("required")),
                       "default": s.get("default"), "description": _first_line(p.get("description") or s.get("description"))})
    body = None
    rb = op.get("requestBody")
    if rb:
        ctype, media = next(iter(rb.get("content", {}).items()), ("application/json", {}))
        schema = deref(media.get("schema", {}), spec)
        required = set(schema.get("required", []))
        fields = [{"name": k, "type": type_of(v), "required": k in required, "default": v.get("default"),
                   "description": _first_line(v.get("description"))}
                  for k, v in schema.get("properties", {}).items()]
        body = {"content_type": ctype, "required": bool(rb.get("required")), "fields": fields,
                "schema_name": schema.get("$ref_name")}
    response = None
    for code, resp in op.get("responses", {}).items():
        if code.startswith("2"):
            content = resp.get("content", {})
            ctypes = list(content)
            schema = deref(content.get("application/json", {}).get("schema", {}), spec) if content else {}
            if schema.get("type") == "array":
                schema = schema.get("items", {})
            response = {"status": code, "content_types": ctypes, "schema_name": schema.get("$ref_name"),
                        "fields": list(schema.get("properties", {}))}
            break
    if with_auth is None:
        with_auth = bool(op.get("security"))
    d = {**{k: row[k] for k in ("method", "path", "operation_id", "tag", "summary")},
         "description": (op.get("description") or "").strip(), "parameters": params, "body": body,
         "response": response}
    d["call_example"], d["curl_example"] = examples(d, base_url, with_auth)
    return d


def examples(d: dict, base_url: str, with_auth: bool) -> tuple[str, str]:
    path = re.sub(r"\{(\w+)(:\w+)?\}", r"<\1>", d["path"])
    query = [(p["name"], f"<{p['name']}>") for p in d["parameters"] if p["in"] == "query" and p["required"]]
    call = ["python3 scripts/agentos.py call", d["method"], shlex.quote(path)]
    call += [f"-q {shlex.quote(f'{k}={v}')}" for k, v in query]
    url = base_url + path + ("?" + "&".join(f"{k}={v}" for k, v in query) if query else "")
    curl = [f"curl -sS -X {d['method']} \"{url}\""]
    if with_auth:
        curl.append('-H "Authorization: Bearer $AGENTOS_TOKEN"')
    body = d["body"]
    if body:
        # Required fields, else one representative optional field so the stub shows the body shape.
        req = [f for f in body["fields"] if f["required"]]
        if not req and body["fields"]:
            req = [next((f for f in body["fields"] if "file" in f["type"]), body["fields"][0])]
        ct = body["content_type"]
        if ct.startswith("multipart/") or ct == "application/x-www-form-urlencoded":
            for f in req:
                v = f"@<{f['name']}-path>" if "file" in f["type"] else f"<{f['name']}>"
                call.append("--form " + shlex.quote(f"{f['name']}={v}"))
                curl.append(("-F " if ct.startswith("multipart/") else "--data-urlencode ") + shlex.quote(f"{f['name']}={v}"))
            if any(f["name"] == "stream" for f in body["fields"]):  # run endpoints default to SSE
                call.append("--form stream=false")
                curl.append(("-F " if ct.startswith("multipart/") else "--data-urlencode ") + "stream=false")
        else:
            stub = json.dumps({f["name"]: _stub(f["name"], f["type"]) for f in req})
            call.append(f"--data {shlex.quote(stub)}")
            curl += ['-H "Content-Type: application/json"', f"-d {shlex.quote(stub)}"]
    return " ".join(call), " \\\n  ".join(curl)


def _stub(name: str, t: str):
    t = t.split(" | ")[0]
    if t.startswith('"'):
        return json.loads(t)  # first enum value
    return {"string": f"<{name}>", "integer": 0, "number": 0, "boolean": False}.get(t, [] if t.startswith("array") else {})


# --------------------------------------------------------------------------- output


def emit(args, data, text: str | None = None) -> None:
    if args.json or not sys.stdout.isatty() or text is None:
        print(json.dumps(data, indent=2, default=str))
    else:
        print(text)


def _table(rows: list[list[str]]) -> str:
    widths = [max(len(str(r[i])) for r in rows) for i in range(len(rows[0]))]
    return "\n".join("  ".join(str(c).ljust(w) for c, w in zip(r, widths)).rstrip() for r in rows)


def _auth_desc(auth: dict | None) -> str:
    if not auth:
        return "none"
    kind, ref = next(iter(auth.items()))
    return f"{kind}:{ref}"


# --------------------------------------------------------------------------- commands


def cmd_instances(args) -> int:
    cfg = load_config()
    insts = cfg["instances"]
    if args.action == "list":
        rows = [{"name": n, "url": i.get("url"), "auth": _auth_desc(i.get("auth")), "source": i.get("source"),
                 "default": n == cfg["default"]} for n, i in insts.items()]
        text = _table([["NAME", "URL", "AUTH", "SOURCE"]] + [[("* " if r["default"] else "  ") + r["name"], r["url"],
                       r["auth"], r["source"] or ""] for r in rows]) if rows else "No instances. Add one: instances add NAME --url URL"
        emit(args, rows, text)
        return OK
    if args.action == "show":
        inst = resolve_instance(args.name or args.instance)
        info = {k: inst.get(k) for k in ("name", "url", "source", "via")}
        auth = inst.get("auth")
        info["auth"] = _auth_desc(auth)
        if auth:
            kind, ref = next(iter(auth.items()))
            if kind == "file":
                info["token_present"] = bool(load_credentials().get(ref))
            elif kind == "env":
                info["token_present"] = bool(os.environ.get(ref))
        emit(args, info, "\n".join(f"{k}: {v}" for k, v in info.items() if v is not None))
        return OK
    name = args.name
    if args.action == "add":
        if not NAME_RE.match(name):
            raise AgentOSError(f"Invalid instance name '{name}': use letters, digits, '-' and '_'.")
        if name in insts and not args.force:
            raise AgentOSError(f"Instance '{name}' exists. Pass --force to replace it.")
        try:
            u = urllib.parse.urlsplit(args.inst_url)
            u.port  # raises on a non-numeric or out-of-range port
        except ValueError:
            u = None
        if not u or u.scheme not in ("http", "https") or not u.hostname or any(c.isspace() for c in args.inst_url):
            raise AgentOSError(f"--url must look like http(s)://host[:port], got '{args.inst_url}'.")
        entry = {"url": args.inst_url.rstrip("/")}
        if args.source:
            entry["source"] = str(Path(args.source).expanduser().resolve())
        if args.token_stdin:
            raw = getpass.getpass("Token: ") if sys.stdin.isatty() else sys.stdin.read()
            token = raw.strip()
            if token.startswith("{"):  # `agno tokens create --json` output
                try:
                    token = str(json.loads(token).get("token") or "")
                except (json.JSONDecodeError, AttributeError):
                    token = ""
            if not _usable_token(token):
                raise AgentOSError("--token-stdin read no usable token (expected one token, or JSON with a 'token' key).", AUTH)
            creds = load_credentials()
            creds[name] = token
            save_credentials(creds)
            entry["auth"] = {"file": name}
        elif args.auth_env:
            entry["auth"] = {"env": args.auth_env}
        elif args.auth_cmd:
            entry["auth"] = {"cmd": args.auth_cmd}
        elif args.auth_file:
            entry["auth"] = {"file": args.auth_file}
        insts[name] = entry
        if args.default or not cfg["default"]:
            cfg["default"] = name
        save_config(cfg)
        print(f"Saved instance '{name}' ({entry['url']}, auth {_auth_desc(entry.get('auth'))})"
              + (" as default" if cfg["default"] == name else "") + ". Check it with: status --instance " + name,
              file=sys.stderr)
        return OK
    if name not in insts:
        raise AgentOSError(f"Unknown instance '{name}'.", NOT_FOUND, "Known: " + (", ".join(insts) or "none"))
    if args.action == "default":
        cfg["default"] = name
        save_config(cfg)
        print(f"Default instance: {name}", file=sys.stderr)
        return OK
    # remove
    auth = insts.pop(name).get("auth") or {}
    if cfg["default"] == name:
        cfg["default"] = None
    save_config(cfg)
    key, dropped = auth.get("file"), False
    if key and not any((i.get("auth") or {}).get("file") == key for i in insts.values()):
        creds = load_credentials()
        if creds.pop(key, None) is not None:
            save_credentials(creds)
            dropped = True
    print(f"Removed instance '{name}'" + (" and its stored token" if dropped else "") + ".", file=sys.stderr)
    return OK


def _target(args) -> tuple[dict, dict]:
    inst = resolve_instance(args.instance)
    return inst, auth_headers(inst, args.allow_http)


def cmd_status(args) -> int:
    inst, headers = _target(args)
    out = {"instance": inst.get("name"), "url": inst["url"], "source": inst.get("source"),
           "auth": _auth_desc(inst.get("auth"))}
    with http("GET", inst["url"] + "/health", {}, timeout=args.timeout or 10) as r:
        out["health"] = r.status
    if out["health"] != 200:
        emit(args, out, f"{inst['url']}: /health returned HTTP {out['health']}")
        return SERVER_ERROR
    try:
        info = get_json(inst, "/info", {}, timeout=args.timeout or 10)
    except AgentOSError:
        info = {}  # pre-/info servers
    out.update({k: info.get(k) for k in ("name", "os_id", "agno_version", "auth_mode",
                                         "agent_count", "team_count", "workflow_count")})
    out["mcp"] = (info.get("mcp") or {}).get("enabled")
    code = OK
    if headers or out.get("auth_mode") not in (None, "none"):
        with http("GET", inst["url"] + "/config", headers, timeout=args.timeout or 10) as r:
            out["auth_check"] = "ok" if r.status == 200 else f"HTTP {r.status} on GET /config"
            code = _code_for(r.status)
    if out.get("auth_mode") not in (None, "none") and not headers:
        name = inst.get("name")
        add = (f"instances add {name} --url {inst['url']}" + (f" --source {shlex.quote(inst['source'])}" if inst.get("source") else "")
               + " --token-stdin --force")
        out["hint"] = f"This OS requires auth; configure a token with `{add}`."
    text = "\n".join(f"{k}: {v}" for k, v in out.items() if v is not None)
    emit(args, out, text)
    return code


def cmd_api(args) -> int:
    inst, headers = _target(args)
    spec = load_spec(inst, headers, timeout=args.timeout or 30, refresh=args.refresh)
    ops = operations(spec)
    if args.action == "tags":
        tags: dict[str, dict] = {}
        for o in ops:
            t = tags.setdefault(o["tag"], {"tag": o["tag"], "operations": 0, "disabled": True})
            t["operations"] += 1
            t["disabled"] = t["disabled"] and o["disabled"]
        rows = sorted(tags.values(), key=lambda t: t["tag"].lower())
        emit(args, rows, _table([["TAG", "OPS", ""]] + [[t["tag"], t["operations"], "disabled (503)" if t["disabled"] else ""] for t in rows]))
        return OK
    if args.action == "list":
        if args.tag:
            ops = [o for o in ops if o["tag"].lower() == args.tag.lower()]
            if not ops:
                raise AgentOSError(f"No operations tagged '{args.tag}'.", NOT_FOUND, "See: api tags")
        rows = [{k: o[k] for k in ("method", "path", "operation_id", "tag", "summary")} for o in ops]
        emit(args, rows, _table([["METHOD", "PATH", "OPERATION_ID", "SUMMARY"]]
                                + [[r["method"], r["path"], r["operation_id"], r["summary"]] for r in rows]))
        return OK
    row = find_operation(spec, args.key, args.method)
    d = describe(spec, row, inst["url"], with_auth=bool(headers))
    here = os.path.relpath(os.path.abspath(__file__))
    here = os.path.abspath(__file__) if here.startswith("..") else here
    d["call_example"] = d["call_example"].replace("python3 scripts/agentos.py", "python3 " + shlex.quote(here), 1)
    if inst["via"] == "--instance":
        d["call_example"] = d["call_example"].replace(" call ", f" --instance {shlex.quote(inst['name'])} call ", 1)
    lines = [f"{d['method']} {d['path']}   ({d['operation_id']}, tag {d['tag']})", d["summary"]]
    if d["description"] and d["description"] != d["summary"]:
        lines += ["", d["description"]]
    if d["parameters"]:
        lines += ["", "Parameters:"] + [f"  {p['name']} ({p['in']}, {p['type']}, {'required' if p['required'] else 'optional'}"
                                        + (f", default {json.dumps(p['default'])}" if p["default"] is not None else "") + ")"
                                        + (f"  {p['description']}" if p["description"] else "") for p in d["parameters"]]
    if d["body"]:
        b = d["body"]
        lines += ["", f"Body ({b['content_type']}{', required' if b['required'] else ''}):"]
        lines += [f"  {f['name']}: {f['type']}{' (required)' if f['required'] else ''}"
                  + (f" = {json.dumps(f['default'])}" if f["default"] is not None else "")
                  + (f"  {f['description']}" if f["description"] else "") for f in b["fields"]]
    if d["response"]:
        r = d["response"]
        lines += ["", f"Response {r['status']} ({', '.join(r['content_types']) or 'no body'})"
                  + (f": {r['schema_name']}" if r["schema_name"] else "")
                  + (f" {{{', '.join(r['fields'])}}}" if r["fields"] else "")]
    lines += ["", "Call:", "  " + d["call_example"], "", "curl:", "  " + d["curl_example"]]
    emit(args, d, "\n".join(lines))
    return OK


def cmd_call(args) -> int:
    inst, headers = _target(args)
    headers = dict(headers)
    for k, v in _kv([h.replace(":", "=", 1) for h in args.header or []], "--header"):
        if k.strip().lower() == "authorization":
            raise AgentOSError("Do not pass Authorization with --header; configure the instance's auth instead.", AUTH)
        headers[k.strip()] = v.strip()
    path = args.path if args.path.startswith("/") else "/" + args.path
    query = _kv(args.query, "--query")
    if query:
        path += ("&" if "?" in path else "?") + urllib.parse.urlencode(query)
    body = None
    if args.data is not None and args.form:
        raise AgentOSError("Use --data (JSON) or --form (form fields), not both.")
    if args.data is not None:
        raw = args.data
        if raw == "-":
            raw = sys.stdin.read()
        elif raw.startswith("@"):
            try:
                raw = Path(raw[1:]).expanduser().read_text(encoding="utf-8")
            except OSError as e:
                raise AgentOSError(f"--data {raw}: {e.strerror or e}.")
        try:
            json.loads(raw)
        except json.JSONDecodeError as e:
            raise AgentOSError(f"--data is not valid JSON: {e}")
        body, headers["Content-Type"] = raw.encode(), "application/json"
    elif args.form:
        fields = _kv(args.form, "--form")
        if any(v.startswith("@") for _, v in fields):
            body, headers["Content-Type"] = _multipart(fields)
        else:
            body = urllib.parse.urlencode(fields).encode()
            headers["Content-Type"] = "application/x-www-form-urlencoded"
    with http(args.http_method, inst["url"] + path, headers, body, timeout=args.timeout or 300) as r:
        status = r.status
        if status != 200:
            print(f"HTTP {status} {args.http_method.upper()} {path}", file=sys.stderr)
        if 300 <= status < 400:
            print(f"agentos: not following redirect to {r.headers.get('Location')} (another origin or scheme).\n"
                  "hint: check the path (trailing slash?) and the instance URL's scheme (http behind an https ingress?).",
                  file=sys.stderr)
        if "text/event-stream" in (r.headers.get("Content-Type") or ""):
            for line in r:  # SSE passthrough, line by line
                sys.stdout.write(line.decode(errors="replace"))
                sys.stdout.flush()
            return _code_for(status)
        raw = r.read()
    if raw:
        try:
            print(json.dumps(json.loads(raw), indent=2))
        except ValueError:
            print(raw.decode(errors="replace"))
    return _code_for(status)


# --------------------------------------------------------------------------- CLI

HELP = """\
Operate any Agno AgentOS over its HTTP API. Tokens are injected from your config and never printed.

commands:
  instances list                      Configured instances (* = default)
  instances add NAME --url URL        Register an instance. Auth (pick one; omit for an open dev OS):
      [--token-stdin]                   read a token from stdin (or a hidden prompt) into the 0600
                                        credentials file; accepts a JSON body with a "token" key
      [--auth-env VAR]                  read the token from $VAR at call time (CI)
      [--auth-cmd 'CMD']                run CMD and use its stdout (op read, security, pass); prod/shared
      [--auth-file KEY]                 use an existing entry KEY in the credentials file
      [--source PATH] [--default] [--force]
  instances remove NAME               Remove it (and its stored token if nothing else uses it)
  instances default NAME              Make NAME the default
  instances show [NAME]               Resolved instance: url, source, auth kind, whether a token is present
  status                              /health + /info (version, auth_mode, counts); checks the token on /config
  api tags                            Tags on this instance's live /openapi.json, with op counts. The spec is
                                      cached per URL until /health reports a restart; --refresh refetches
  api list [--tag TAG]                Operations: METHOD PATH OPERATION_ID SUMMARY
  api show KEY [--method M]           One operation, $refs resolved: params, body fields, response, and
                                      ready-to-edit `call` and curl lines. KEY = operationId, /path, or 'METHOD /path'
  call METHOD PATH                    Send a request with auth injected; prints the response body
      [-q k=v ...]                      query parameters
      [--data JSON | --data @file.json | --data -]   JSON body
      [--form k=v ...] [--form k=@file] form body (urlencoded; multipart when any value is @file).
                                        Run/continue/resume endpoints take form fields, not JSON.
      [-H 'Name: value' ...]            extra headers (not Authorization)
      SSE responses (stream=true runs) are passed through line by line.

global flags (before or after the command):
  --instance NAME               target a configured instance (default: $AGENTOS_INSTANCE, then the
                                config default, then the only instance). Nothing else is ever
                                targeted: register a server with `instances add` first
  --json                        JSON output (automatic when stdout is not a terminal)
  --timeout SECONDS             request timeout (call: 300, others: 10-30)
  --allow-http                  allow sending a token over http:// to a non-loopback host

config: $AGENTOS_CONFIG_DIR, else $XDG_CONFIG_HOME/agentos/ (default ~/.config/agentos/): config.toml,
        and tokens in credentials (0600). Spec cache: $XDG_CACHE_HOME/agentos/openapi/ (default ~/.cache/).

exit codes: 0 ok, 1 HTTP 4xx (other) or an unfollowed redirect, 2 usage/config,
            3 not found (404, unknown instance/operation, not an AgentOS),
            4 auth (401/403, missing/unsafe credential, http refusal), 5 unreachable, 6 server error (5xx)

examples:
  python3 scripts/agentos.py --instance staging-admin call POST /service-accounts --data '{"name": "acmedev-bot"}' \\
    | python3 scripts/agentos.py instances add staging --url https://agentos.acmedev.example --token-stdin
  python3 scripts/agentos.py status
  python3 scripts/agentos.py api show create_agent_run
  python3 scripts/agentos.py call GET /agents
  python3 scripts/agentos.py call POST /agents/helper/runs --form message='Summarize open tickets' --form stream=false
  python3 scripts/agentos.py call POST /memories --data '{"memory": "Prefers short answers", "user_id": "devuser@acmedev"}'
"""


def build_parser() -> argparse.ArgumentParser:
    # Global flags are accepted before or after the command. `instances add` owns --url itself.
    output = argparse.ArgumentParser(add_help=False)
    output.add_argument("--json", action="store_true", default=argparse.SUPPRESS)
    common = argparse.ArgumentParser(add_help=False, parents=[output])
    common.add_argument("--instance", default=argparse.SUPPRESS)
    common.add_argument("--timeout", type=float, default=argparse.SUPPRESS)
    common.add_argument("--allow-http", action="store_true", default=argparse.SUPPRESS)

    p = argparse.ArgumentParser(prog="agentos.py", description=HELP, parents=[common],
                                formatter_class=argparse.RawDescriptionHelpFormatter, usage="%(prog)s [global flags] COMMAND ...")
    sub = p.add_subparsers(dest="command", required=True, metavar="COMMAND")

    inst = sub.add_parser("instances", parents=[common], help="manage instances")
    isub = inst.add_subparsers(dest="action", required=True)
    isub.add_parser("list", parents=[common])
    a = isub.add_parser("add", parents=[output])
    a.add_argument("name")
    a.add_argument("--url", dest="inst_url", required=True)
    a.add_argument("--source")
    g = a.add_mutually_exclusive_group()
    g.add_argument("--token-stdin", action="store_true")
    g.add_argument("--auth-env", metavar="VAR")
    g.add_argument("--auth-cmd", metavar="CMD")
    g.add_argument("--auth-file", metavar="KEY")
    a.add_argument("--default", action="store_true")
    a.add_argument("--force", action="store_true")
    for action in ("remove", "default"):
        isub.add_parser(action, parents=[common]).add_argument("name")
    isub.add_parser("show", parents=[common]).add_argument("name", nargs="?")

    sub.add_parser("status", parents=[common], help="health, info and auth check")

    api = sub.add_parser("api", parents=[common], help="browse the live OpenAPI spec")
    asub = api.add_subparsers(dest="action", required=True)
    refresh = argparse.ArgumentParser(add_help=False)
    refresh.add_argument("--refresh", action="store_true", help="refetch the spec instead of using the cache")
    asub.add_parser("tags", parents=[common, refresh])
    asub.add_parser("list", parents=[common, refresh]).add_argument("--tag")
    s = asub.add_parser("show", parents=[common, refresh])
    s.add_argument("key")
    s.add_argument("--method")

    c = sub.add_parser("call", parents=[common], help="send a request")
    c.add_argument("http_method", metavar="METHOD", type=str.upper, choices=[m.upper() for m in METHODS])
    c.add_argument("path")
    c.add_argument("-q", "--query", action="append")
    c.add_argument("--data")
    c.add_argument("--form", action="append")
    c.add_argument("-H", "--header", action="append")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    for k, v in (("instance", None), ("json", False), ("timeout", None), ("allow_http", False)):
        if not hasattr(args, k):
            setattr(args, k, v)
    handler = {"instances": cmd_instances, "status": cmd_status, "api": cmd_api, "call": cmd_call}[args.command]
    try:
        return handler(args)
    except AgentOSError as e:
        print(f"agentos: {e}", file=sys.stderr)
        if e.hint:
            print(f"hint: {e.hint}", file=sys.stderr)
        return e.code
    except (TimeoutError, ConnectionError, HTTPException) as e:
        # Raised while reading a response body, after the request was sent.
        print(f"agentos: connection failed while reading the response ({type(e).__name__}).", file=sys.stderr)
        print("hint: a slow run or eval? raise --timeout (call defaults to 300 s).", file=sys.stderr)
        return UNREACHABLE
    except KeyboardInterrupt:
        return 130
    except BrokenPipeError:
        return OK


if __name__ == "__main__":
    sys.exit(main())
