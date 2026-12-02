"""Orchestrator graph: the only agent with conversation memory. Specialists are tools it calls."""
from typing import Annotated, TypedDict

from langchain.chat_models import init_chat_model
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import StructuredTool
from langgraph.errors import GraphBubbleUp
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
import os

from config import LIMITS
from loop import content_text, run_loop
from prompts import BOOKING, KITCHEN, ORCHESTRATOR
from tools import tools_for
import trace


def make_llm():
    kw = {"temperature": 0}
    if os.environ.get("LLM_BASE_URL"):
        kw["base_url"] = os.environ["LLM_BASE_URL"]
    return init_chat_model(os.environ["LLM_MODEL"], model_provider=os.environ.get("LLM_PROVIDER"), **kw)


def now_str():
    from mcp_server import _now
    return _now().strftime("%A %Y-%m-%d %H:%M")


async def run_specialist(role, instruction, config, llm, all_tools):
    prompt = {"booking": BOOKING, "kitchen": KITCHEN}[role].format(now=now_str())
    trace.log("orchestrator", "delegate", to=role, instruction=instruction)
    msgs = await run_loop(role, llm, tools_for(role, all_tools), prompt,
                          [HumanMessage(instruction)], config, LIMITS[role])
    final = next((m for m in reversed(msgs) if isinstance(m, AIMessage) and not m.tool_calls), None)
    return content_text(final) if final else "(no answer)"


class State(TypedDict):
    messages: Annotated[list, add_messages]
    model_calls: int
    tool_calls: dict


def build_orchestrator(llm, all_tools, checkpointer):
    async def ask_booking(request: str, config: RunnableConfig) -> str:
        """Ask the Booking specialist about the guest's own booking, or to request check-in/checkout.
        Give a complete, self-contained instruction (it cannot see the chat)."""
        return await run_specialist("booking", request, config, llm, all_tools)

    async def ask_kitchen(request: str, config: RunnableConfig) -> str:
        """Ask the Kitchen specialist about the menu, stock, kitchen hours, or to place a food order.
        Give a complete, self-contained instruction (it cannot see the chat)."""
        return await run_specialist("kitchen", request, config, llm, all_tools)

    specialists = {t.name: t for t in (
        StructuredTool.from_function(coroutine=ask_booking, name="ask_booking", description=ask_booking.__doc__),
        StructuredTool.from_function(coroutine=ask_kitchen, name="ask_kitchen", description=ask_kitchen.__doc__))}
    bound = llm.bind_tools(list(specialists.values()))
    cap, tool_caps = LIMITS["orchestrator"]["model_calls"], LIMITS["orchestrator"]["tool_calls"]

    async def agent(state: State, config: RunnableConfig):
        if state["model_calls"] >= cap:
            trace.log("orchestrator", "limit", kind="model_calls", limit=cap)
            return {"messages": [AIMessage(f"[orchestrator stopped: reached the limit of {cap} model calls for this request.]")]}
        ai = await bound.ainvoke([SystemMessage(ORCHESTRATOR.format(now=now_str()))] + state["messages"], config)
        trace.log("orchestrator", "model_call", n=state["model_calls"] + 1,
                  tool_calls=[(t["name"], t["args"]) for t in ai.tool_calls])
        return {"messages": [ai], "model_calls": state["model_calls"] + 1}

    async def tools_node(state: State, config: RunnableConfig):
        counts, out, stop = dict(state["tool_calls"]), [], None
        for tc in state["messages"][-1].tool_calls:      # sequential: keeps approval order deterministic
            tool = specialists.get(tc["name"])
            if tool is None:
                result = f"Unknown tool '{tc['name']}'."
            elif counts.get(tc["name"], 0) >= tool_caps.get(tc["name"], 1):
                n = tool_caps.get(tc["name"], 1)
                trace.log("orchestrator", "limit", kind="tool_calls", tool=tc["name"], limit=n)
                result, stop = "Not run: per-request limit reached.", \
                    f"[orchestrator stopped: '{tc['name']}' reached its limit of {n} calls for this request.]"
            else:
                counts[tc["name"]] = counts.get(tc["name"], 0) + 1
                try:
                    result = await tool.ainvoke(tc["args"], config)
                except GraphBubbleUp:
                    raise
                except Exception as e:
                    result = f"ERROR: {e}"
            out.append(ToolMessage(content=str(result), tool_call_id=tc["id"], name=tc["name"]))
        if stop:
            out.append(AIMessage(stop))
        return {"messages": out, "tool_calls": counts}

    g = StateGraph(State)
    g.add_node("agent", agent)
    g.add_node("tools", tools_node)
    g.add_edge(START, "agent")
    g.add_conditional_edges("agent", lambda s: "tools" if getattr(s["messages"][-1], "tool_calls", None) else END)
    g.add_conditional_edges("tools", lambda s: END if isinstance(s["messages"][-1], AIMessage) else "agent")
    return g.compile(checkpointer=checkpointer)   # checkpointer = short-term memory + pause/resume
