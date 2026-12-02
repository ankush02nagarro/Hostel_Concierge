import asyncio
from langchain_core.messages import AIMessage
from langchain_core.tools import StructuredTool

from loop import run_loop


class LoopingLLM:
    """Fake model that never stops calling tool 't'."""
    def bind_tools(self, tools):
        return self

    async def ainvoke(self, msgs, config=None):
        return AIMessage(content="", tool_calls=[{"name": "t", "args": {}, "id": f"c{len(msgs)}"}])


async def _t(**kw):
    return "ok"


TOOL = StructuredTool(name="t", description="t", coroutine=_t, args_schema={"type": "object", "properties": {}})


def final(msgs):
    return msgs[-1].content


def test_model_call_cap_stops_loop():
    msgs = asyncio.run(run_loop("x", LoopingLLM(), {"t": TOOL}, "sys", [], {}, {"model_calls": 3, "tool_calls": {"t": 99}}))
    assert "limit of 3 model calls" in final(msgs)
    assert sum(1 for m in msgs if isinstance(m, AIMessage) and m.tool_calls) == 3


def test_tool_call_cap_stops_loop():
    msgs = asyncio.run(run_loop("x", LoopingLLM(), {"t": TOOL}, "sys", [], {}, {"model_calls": 10, "tool_calls": {"t": 2}}))
    assert "tool 't' reached its limit of 2" in final(msgs)
    assert sum(1 for m in msgs if getattr(m, "content", "") == "ok") == 2   # only 2 real runs
