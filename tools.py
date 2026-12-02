"""Loads tools over MCP, enforces allow-lists, injects app context, and gates approvals in code."""
import copy
import json
import os
import sys
from pathlib import Path

from langchain_core.runnables import RunnableConfig
from langchain_core.tools import BaseTool, StructuredTool
from langgraph.types import interrupt

from config import ALLOWLISTS, APPROVAL_TOOLS, HIDDEN_ARGS
import trace

ROOT = Path(__file__).parent


class ToolNotAllowed(Exception):
    pass


def _text(out):
    if isinstance(out, tuple):
        out = out[0]
    if isinstance(out, list):
        return "".join(b.get("text", "") if isinstance(b, dict) else str(b) for b in out)
    return str(out)


async def load_mcp_tools() -> dict:
    from langchain_mcp_adapters.client import MultiServerMCPClient
    conn = {"command": sys.executable, "args": [str(ROOT / "mcp_server.py")], "transport": "stdio"}
    # The MCP stdio client only forwards a small allow-list of env vars, so pass the demo settings explicitly
    # (and nothing else: the API key must not leak into the tool server process).
    env = {k: os.environ[k] for k in ("MOCK_NOW", "HOSTEL_STATE") if os.environ.get(k)}
    if env:
        conn["env"] = env
    client = MultiServerMCPClient({"hostel": conn})
    return {t.name: t for t in await client.get_tools()}


def wrap(base: BaseTool) -> StructuredTool:
    """Hide context args from the model, inject them from the app, and gate approval tools."""
    schema = copy.deepcopy(base.args_schema) if isinstance(base.args_schema, dict) \
        else base.args_schema.model_json_schema()
    props = schema.setdefault("properties", {})
    accepted = set(props)
    for k in HIDDEN_ARGS:
        props.pop(k, None)
    schema["required"] = [r for r in schema.get("required", []) if r in props]
    needs_approval = base.name in APPROVAL_TOOLS

    async def run(config: RunnableConfig, **kwargs):
        ctx = config["configurable"]["ctx"]               # set by the app, never by the model
        args = {k: v for k, v in kwargs.items() if k in props}   # drop anything the model sneaks in
        injected = dict(args)
        if "guest_id" in accepted:
            injected["guest_id"] = ctx["guest_id"]
        if "room" in accepted:
            injected["room"] = ctx["room"]
        if needs_approval:
            check = json.loads(_text(await base.ainvoke({**injected, "dry_run": True})))
            if not check.get("ok"):
                trace.log(base.name, "refused_before_approval", result=check)
                return json.dumps(check)
            trace.log(base.name, "approval_requested", proposal=check["proposal"])
            decision = interrupt({"tool": base.name, "proposal": check["proposal"], "args": args})
            approved = isinstance(decision, dict) and decision.get("approve") is True
            trace.log(base.name, "approval_decision", approved=approved)
            if not approved:
                return json.dumps({"ok": False, "code": "REJECTED_BY_GUEST",
                                   "message": "The guest rejected this action. Nothing was done."})
            injected["dry_run"] = False
        result = _text(await base.ainvoke(injected))
        trace.log(base.name, "tool_result", result=result[:300])
        return result

    return StructuredTool(name=base.name, description=base.description, args_schema=schema, coroutine=run)


def tools_for(role: str, all_tools: dict) -> dict:
    """Build only the tools on the role's allow-list. Nothing else is ever handed to the agent."""
    return {name: wrap(all_tools[name]) for name in ALLOWLISTS[role]}


def get_tool(role: str, name: str, all_tools: dict):
    if name not in ALLOWLISTS[role]:
        raise ToolNotAllowed(f"'{role}' specialist may not use '{name}'")
    return tools_for(role, all_tools)[name]
