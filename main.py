"""CLI app. The guest is 'logged in' via --guest; the model never sees or sets guest_id/room."""
import argparse
import asyncio
import json
import sys
from pathlib import Path

from dotenv import load_dotenv
from langchain_core.messages import AIMessage, HumanMessage
from langgraph.checkpoint.memory import MemorySaver
from langgraph.types import Command

from loop import content_text
from orchestrator import build_orchestrator, make_llm
from tools import load_mcp_tools
import trace

REFERENCE = [
    ("R1", ["When is my checkout, and which room am I in?"]),
    ("R2", ["Check me out tomorrow at 7 am."]),
    ("R3", ["Order a veg sandwich and a coffee to my room."]),
    ("R4", ["Is the kitchen open now?", "and what's on the menu?"]),
    ("R5", ["I check out at 7 am tomorrow, can I get breakfast ready?"]),
    ("R6", ["Show me the booking for room 204."]),
    ("R7", ["What's the weather today?"]),
]


async def main():
    load_dotenv()
    for stream in (sys.stdout, sys.stderr):      # model replies contain characters a Windows console can't print
        stream.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser()
    ap.add_argument("--guest", default="g1", help="logged-in guest id (g1 = room 305)")
    ap.add_argument("--reference", action="store_true", help="run R1-R7 and save out/reference_run.md")
    ap.add_argument("--auto", choices=["ask", "approve", "reject"], default="ask")
    args = ap.parse_args()

    guest = next(g for g in json.loads((Path(__file__).parent / "data/guests.json").read_text()) if g["id"] == args.guest)
    ctx = {"guest_id": guest["id"], "room": guest["room"]}          # from the app, not the model
    graph = build_orchestrator(make_llm(), await load_mcp_tools(), MemorySaver())
    log = []

    def decide(req):
        print(f"\n  APPROVAL NEEDED [{req['tool']}]: {req['proposal']}")
        if args.auto != "ask":
            print(f"  (auto-{args.auto})")
            return args.auto == "approve"
        return input("  Approve? [y/N] ").strip().lower() == "y"

    async def turn(thread, text):
        cfg = {"configurable": {"thread_id": thread, "ctx": ctx}}
        inp = {"messages": [HumanMessage(text)], "model_calls": 0, "tool_calls": {}}   # limits reset per request
        while True:
            await graph.ainvoke(inp, cfg)
            state = await graph.aget_state(cfg)
            pending = [i for t in state.tasks for i in t.interrupts]
            if not pending:
                break
            inp = Command(resume={"approve": decide(pending[0].value)})
        last = next(m for m in reversed(state.values["messages"]) if isinstance(m, AIMessage))
        return content_text(last)

    if args.reference:
        Path("out/trace.jsonl").unlink(missing_ok=True)
        for label, prompts in REFERENCE:
            trace.set_label(label)
            for p in prompts:
                print(f"\n[{label}] guest: {p}")
                reply = await turn(f"ref-{label}", p)
                print(f"[{label}] concierge: {reply}")
                log.append(f"### {label}\n**Guest:** {p}\n\n**Concierge:** {reply}\n")
        Path("out/reference_run.md").write_text("\n".join(log), encoding="utf-8")
        return
    thread = "session-1"
    print(f"Sunrise Hostel concierge. Logged in as {guest['name']} (room {guest['room']}). Ctrl-C to quit.")
    while True:
        text = input("\nyou> ").strip()
        if text:
            print("concierge>", await turn(thread, text))


if __name__ == "__main__":
    asyncio.run(main())
