"""A reference AgentOS with every opt-in router enabled, used only to generate docs/api.

It boots without a model key: models get a placeholder OPENAI_API_KEY (overriding any real one
in the environment), so runs fail with a model error instead of calling OpenAI for real.
Enabled: SqliteDb (sessions, memory, learnings, evals, metrics, traces, components,
schedules, approvals, service accounts), Knowledge (contents db only, no vector db or embedder),
Registry, scheduler, tracing, MCP (/mcp), durable queue (in-memory store) and A2A.
Channel interfaces (Slack, Telegram, WhatsApp, AG-UI) are left out: they need provider
credentials and are integration-specific.

Run from a local agno checkout (or pin a PyPI version instead of the path):

    uv run --no-project --with '<agno>/libs/agno[os,sqlite,mcp,a2a,openai]' --with greenlet \
        python tools/reference_os.py serve --port 7791

    uv run ... python tools/reference_os.py dump openapi.json     # no server needed

Set OS_SECURITY_KEY in the environment to run it in security_key auth mode.
"""

import argparse
import json
import os
import tempfile

# Always the placeholder, even when the shell has a real key: runs must fail, never bill.
os.environ["OPENAI_API_KEY"] = "sk-placeholder-not-a-real-key"

from agno.agent import Agent  # noqa: E402
from agno.db.sqlite import SqliteDb  # noqa: E402
from agno.job_queue import QueueConfig  # noqa: E402
from agno.job_queue.store import InMemoryQueueStore  # noqa: E402
from agno.knowledge.knowledge import Knowledge  # noqa: E402
from agno.models.openai import OpenAIChat  # noqa: E402
from agno.os import AgentOS  # noqa: E402
from agno.registry import Registry  # noqa: E402
from agno.team import Team  # noqa: E402
from agno.workflow import Workflow  # noqa: E402
from agno.workflow.step import Step  # noqa: E402


def build(port: int, db_file: str):
    db = SqliteDb(db_file=db_file)
    model = OpenAIChat(id="gpt-4o-mini")
    kb = Knowledge(name="Docs KB", contents_db=db)
    agent = Agent(id="helper", name="Helper", model=model, db=db, knowledge=kb, enable_agentic_memory=True)
    team = Team(id="crew", name="Crew", members=[agent], model=model, db=db)
    workflow = Workflow(id="pipeline", name="Pipeline", steps=[Step(name="answer", agent=agent)], db=db)
    agent_os = AgentOS(
        id="reference-os",
        name="Reference OS",
        db=db,
        agents=[agent],
        teams=[team],
        workflows=[workflow],
        knowledge=[kb],
        registry=Registry(name="reference", models=[model], dbs=[db]),
        scheduler=True,
        scheduler_base_url=f"http://127.0.0.1:{port}",
        tracing=True,
        mcp=True,
        a2a_interface=True,
        queue=QueueConfig(durable=True, db=InMemoryQueueStore()),
    )
    return agent_os.get_app()


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("serve")
    s.add_argument("--port", type=int, default=7791)
    s.add_argument("--host", default="127.0.0.1")
    d = sub.add_parser("dump")
    d.add_argument("out")
    p.add_argument("--db", help="SQLite file (default: a fresh temp file)")
    args = p.parse_args()
    db_file = args.db or os.path.join(tempfile.mkdtemp(prefix="agentos-ref-"), "ref.db")
    app = build(getattr(args, "port", 7791), db_file)
    if args.cmd == "dump":
        with open(args.out, "w") as f:
            json.dump(app.openapi(), f, indent=1)
        return
    import uvicorn

    uvicorn.run(app, host=args.host, port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
