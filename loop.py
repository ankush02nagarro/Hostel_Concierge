"""Bounded tool-calling loop used by the specialists (caps on model calls and per-tool calls)."""
from collections import Counter

from langchain_core.messages import AIMessage, SystemMessage, ToolMessage
from langgraph.errors import GraphBubbleUp

import trace


def content_text(m):
    c = m.content
    if isinstance(c, list):
        return "".join(b.get("text", "") for b in c if isinstance(b, dict))
    return c or ""


async def run_loop(name, llm, tools: dict, system: str, messages: list, config, limits: dict):
    bound = llm.bind_tools(list(tools.values()))
    cap, tool_caps = limits["model_calls"], limits["tool_calls"]
    calls, counts, new = 0, Counter(), []
    while True:
        if calls >= cap:
            trace.log(name, "limit", kind="model_calls", limit=cap)
            new.append(AIMessage(f"[{name} agent stopped: reached the limit of {cap} model calls for this request.]"))
            return new
        ai = await bound.ainvoke([SystemMessage(system)] + messages + new, config)
        calls += 1
        trace.log(name, "model_call", n=calls, tool_calls=[(t["name"], t["args"]) for t in ai.tool_calls])
        new.append(ai)
        if not ai.tool_calls:
            return new
        stop = None
        for tc in ai.tool_calls:
            tool = tools.get(tc["name"])
            if tool is None:
                trace.log(name, "tool_not_available", tool=tc["name"])
                result = f"Tool '{tc['name']}' is not available to this agent."
            elif counts[tc["name"]] >= tool_caps.get(tc["name"], 1):
                n = tool_caps.get(tc["name"], 1)
                trace.log(name, "limit", kind="tool_calls", tool=tc["name"], limit=n)
                result = "Not run: per-request tool limit reached."
                stop = f"[{name} agent stopped: tool '{tc['name']}' reached its limit of {n} calls for this request.]"
            else:
                counts[tc["name"]] += 1
                try:
                    result = await tool.ainvoke(tc["args"], config)
                except GraphBubbleUp:          # approval pause must propagate to the top
                    raise
                except Exception as e:
                    result = f"ERROR: {e}"
            new.append(ToolMessage(content=str(result), tool_call_id=tc["id"], name=tc["name"]))
        if stop:
            new.append(AIMessage(stop))
            return new
