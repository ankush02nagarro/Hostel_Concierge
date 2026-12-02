"""Web UI for the demo: chat, Approve/Reject buttons and a live agent trace.

It drives the very same orchestrator graph, MCP tools and approval pause as main.py; only the front end differs.
Run:  python ui_server.py --mock-now 2026-12-02T08:30:00
"""
import argparse
import asyncio
import json
import os
import threading
import uuid
import webbrowser
from collections import Counter
from contextlib import asynccontextmanager
from pathlib import Path

from dotenv import load_dotenv
from langchain_core.messages import AIMessage, HumanMessage
from langgraph.checkpoint.memory import MemorySaver
from langgraph.types import Command
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse
from starlette.routing import Route

import mcp_server
import trace
from config import LIMITS
from loop import content_text, run_loop
from main import REFERENCE
from orchestrator import build_orchestrator, make_llm
from tools import load_mcp_tools, tools_for

ROOT = Path(__file__).parent

WHAT_IT_TESTS = {
    "R1": "Delegation to Booking, read tool",
    "R2": "Booking approval flow",
    "R3": "Kitchen approval flow",
    "R4": "Memory, follow-up question",
    "R5": "Both specialists, one answer",
    "R6": "Blocked: another room (extra credit)",
    "R7": "Out of scope",
}


class LoopingLLM:
    """Stand-in model for the limit demo: it never stops calling get_menu_status.
    The tools and the limits it runs into are the real ones."""

    def bind_tools(self, tools):
        return self

    async def ainvoke(self, msgs, config=None):
        return AIMessage(content="", tool_calls=[{"name": "get_menu_status", "args": {}, "id": f"loop{len(msgs)}"}])


def create_app(llm=None, guest_id="g1"):
    S = {"events": [], "replay": Counter(), "lock": asyncio.Lock(), "thread": uuid.uuid4().hex}
    guest = next(g for g in json.loads((ROOT / "data" / "guests.json").read_text()) if g["id"] == guest_id)
    S["ctx"] = {"guest_id": guest["id"], "room": guest["room"]}      # from the app, never from the model

    def ev_key(rec):
        return json.dumps({k: v for k, v in rec.items() if k not in ("t", "run")}, sort_keys=True, default=str)

    def on_event(rec):
        # After an approval, LangGraph re-runs the interrupted step, so the specialist's earlier (read-only)
        # events fire a second time. Drop exactly those replays; genuinely repeated events are kept.
        key = ev_key(rec)
        if S["replay"][key] > 0:
            S["replay"][key] -= 1
            return
        S["events"].append(rec)

    def clear_events():
        S["events"].clear()
        S["replay"].clear()

    def cfg():
        return {"configurable": {"thread_id": S["thread"], "ctx": S["ctx"]}}

    async def pending():
        st = await S["graph"].aget_state(cfg())
        return [i.value for t in st.tasks for i in t.interrupts], st

    def snapshot():
        room = S["ctx"]["room"]
        booking = json.loads(mcp_server.get_my_booking(S["ctx"]["guest_id"], room)).get("booking")
        menu = json.loads(mcp_server.get_menu_status())
        names = {m["id"]: m["name"] for m in menu["menu"]}
        orders = [{"ref": f"ORD-{2001 + i}",
                   "items": [{"name": names.get(l["item_id"], l["item_id"]), "qty": l["qty"]} for l in o["items"]]}
                  for i, o in enumerate(mcp_server._state()["orders"]) if o["room"] == room]
        return {"guest": {"name": guest["name"], "room": room}, "now": menu["now"], "booking": booking,
                "kitchen": {"open": menu["kitchen_open"], "meal": menu["current_meal"], "hours": menu["hours"]},
                "menu": menu["menu"], "orders": orders}

    def respond(res):
        return JSONResponse({**res, "events": S["events"], "snapshot": snapshot()})

    def err(message, code):
        return JSONResponse({"error": message}, status_code=code)

    async def advance(inp):
        try:
            await S["graph"].ainvoke(inp, cfg())
        except Exception as e:               # e.g. bad API key: show it in the chat, don't crash the server
            trace.log("app", "error", error=f"{type(e).__name__}: {e}")
            return {"status": "error", "error": f"{type(e).__name__}: {e}"}
        pend, st = await pending()
        if pend:
            return {"status": "approval", "approval": {"tool": pend[0]["tool"], "proposal": pend[0]["proposal"]}}
        last = next((m for m in reversed(st.values["messages"]) if isinstance(m, AIMessage)), None)
        return {"status": "done", "reply": content_text(last) if last else ""}

    @asynccontextmanager
    async def lifespan(app):
        S["all_tools"] = await load_mcp_tools()
        S["graph"] = build_orchestrator(llm or make_llm(), S["all_tools"], MemorySaver())
        trace.LISTENERS.append(on_event)
        try:
            yield
        finally:
            trace.LISTENERS.remove(on_event)

    async def index(request: Request):
        return FileResponse(ROOT / "ui" / "index.html")

    async def status(request: Request):
        pend, _ = await pending()
        return JSONResponse({"snapshot": snapshot(), "pending": pend[0] if pend else None})

    async def reference(request: Request):
        return JSONResponse([{"id": label, "tests": WHAT_IT_TESTS.get(label, ""), "prompts": prompts}
                             for label, prompts in REFERENCE])

    async def events(request: Request):
        since = int(request.query_params.get("since", 0))
        return JSONResponse({"events": S["events"][since:]})

    async def chat(request: Request):
        text = ((await request.json()).get("text") or "").strip()
        if not text:
            return err("Empty message.", 400)
        if S["lock"].locked():
            return err("Another request is still running.", 409)
        async with S["lock"]:
            pend, _ = await pending()
            if pend:
                return err("Approve or reject the pending request first.", 409)
            clear_events()                                              # limits and trace are per request
            res = await advance({"messages": [HumanMessage(text)], "model_calls": 0, "tool_calls": {}})
        return respond(res)

    async def approve(request: Request):
        ok = bool((await request.json()).get("approve"))
        if S["lock"].locked():
            return err("Another request is still running.", 409)
        async with S["lock"]:
            pend, _ = await pending()
            if not pend:
                return err("Nothing is waiting for approval.", 409)
            S["replay"] = Counter(ev_key(e) for e in S["events"])       # events the resume will replay
            res = await advance(Command(resume={"approve": ok}))
            S["replay"].clear()
        return respond(res)

    async def limit_demo(request: Request):
        kind = (await request.json()).get("kind", "tool")
        if S["lock"].locked():
            return err("Another request is still running.", 409)
        async with S["lock"]:
            clear_events()
            limits = LIMITS["kitchen"] if kind == "tool" else \
                {"model_calls": 3, "tool_calls": {"get_menu_status": 99}}
            msgs = await run_loop("kitchen", LoopingLLM(), tools_for("kitchen", S["all_tools"]), "Loop demo",
                                  [HumanMessage("(simulated) keep checking the menu forever")], cfg(), limits)
        return respond({"status": "done", "reply": content_text(msgs[-1]), "simulated": True})

    async def reset(request: Request):
        if S["lock"].locked():
            return err("Another request is still running.", 409)
        async with S["lock"]:
            S["thread"] = uuid.uuid4().hex                              # new conversation
            clear_events()
            mcp_server.state_path().unlink(missing_ok=True)             # forget mock orders and check-ins
        return JSONResponse({"snapshot": snapshot()})

    return Starlette(lifespan=lifespan, routes=[
        Route("/", index),
        Route("/api/status", status),
        Route("/api/reference", reference),
        Route("/api/events", events),
        Route("/api/chat", chat, methods=["POST"]),
        Route("/api/approve", approve, methods=["POST"]),
        Route("/api/limit-demo", limit_demo, methods=["POST"]),
        Route("/api/reset", reset, methods=["POST"]),
    ])


def main():
    load_dotenv()
    ap = argparse.ArgumentParser()
    ap.add_argument("--guest", default="g1", help="logged-in guest id (g1 = room 305)")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--mock-now", help="fixed clock, e.g. 2026-12-02T08:30:00 (kitchen open 07:00-10:30)")
    ap.add_argument("--no-browser", action="store_true")
    args = ap.parse_args()
    if args.mock_now:
        os.environ["MOCK_NOW"] = args.mock_now
    url = f"http://{args.host}:{args.port}"
    print(f"Sunrise Hostel UI on {url}  (clock: {os.environ.get('MOCK_NOW', 'real time')})  Ctrl-C to stop", flush=True)
    if not args.no_browser:
        threading.Timer(2.5, webbrowser.open, [url]).start()
    import uvicorn
    uvicorn.run(create_app(guest_id=args.guest), host=args.host, port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
