"""UI API tests with a scripted stand-in model (no API key needed). Real graph, real MCP tool server."""
import pytest
from langchain_core.messages import AIMessage, ToolMessage
from starlette.testclient import TestClient

import trace
import ui_server


class ScriptedLLM:
    """Orders 1 Veg Sandwich + 1 Coffee via the Kitchen specialist; echoes whatever the tool returned."""

    def bind_tools(self, tools):
        return self

    async def ainvoke(self, msgs, config=None):
        system = msgs[0].content
        results = [m for m in msgs if isinstance(m, ToolMessage)]
        if "concierge for Sunrise" in system:
            if not results:
                return AIMessage("", tool_calls=[{"name": "ask_kitchen", "id": "o1", "args": {
                    "request": "Order 1 Veg Sandwich (m1) and 1 Coffee (m2) to the guest's room."}}])
            return AIMessage(results[-1].content)
        if "Kitchen specialist" in system:
            if not results:
                return AIMessage("", tool_calls=[{"name": "place_order", "id": "k1", "args": {
                    "items": [{"item_id": "m1", "qty": 1}, {"item_id": "m2", "qty": 1}]}}])
            return AIMessage(results[-1].content)
        raise AssertionError("unexpected agent")


@pytest.fixture
def make_client(monkeypatch, tmp_path):
    clients = []

    def make(now):
        monkeypatch.setenv("MOCK_NOW", now)
        monkeypatch.setenv("HOSTEL_STATE", str(tmp_path / "state.json"))     # never touch the real out/state.json
        monkeypatch.setattr(trace, "PATH", tmp_path / "trace.jsonl")
        c = TestClient(ui_server.create_app(llm=ScriptedLLM()))
        c.__enter__()
        clients.append(c)
        return c

    yield make
    for c in clients:
        c.__exit__(None, None, None)


BREAKFAST = "2026-12-02T08:30:00"
CLOSED = "2026-12-02T03:00:00"


def test_status_and_reference_prompts(make_client):
    c = make_client(BREAKFAST)
    snap = c.get("/api/status").json()["snapshot"]
    assert snap["guest"] == {"name": "Aarav Sharma", "room": "305"}
    assert snap["booking"]["status"] == "checked-in"
    assert snap["kitchen"]["open"] is True and snap["orders"] == []
    refs = {r["id"]: r["prompts"] for r in c.get("/api/reference").json()}
    assert list(refs) == ["R1", "R2", "R3", "R4", "R5", "R6", "R7"]
    assert len(refs["R4"]) == 2


def test_order_waits_for_approval_then_places(make_client):
    c = make_client(BREAKFAST)
    r = c.post("/api/chat", json={"text": "Order a veg sandwich and a coffee to my room."}).json()
    assert r["status"] == "approval" and "Veg Sandwich" in r["approval"]["proposal"]
    assert r["snapshot"]["orders"] == []                                    # nothing placed before approval
    assert c.post("/api/chat", json={"text": "hello"}).status_code == 409   # conversation is paused
    assert c.get("/api/status").json()["pending"]["tool"] == "place_order"
    done = c.post("/api/approve", json={"approve": True}).json()
    assert done["status"] == "done" and "DONE" in done["reply"]
    assert len(done["snapshot"]["orders"]) == 1
    kinds = [e["event"] for e in done["events"]]
    assert "delegate" in kinds and "approval_requested" in kinds and "approval_decision" in kinds
    assert kinds.count("delegate") == 1 and kinds.count("approval_requested") == 1   # resume replays are hidden


def test_rejected_order_is_not_placed(make_client):
    c = make_client(BREAKFAST)
    c.post("/api/chat", json={"text": "Order a veg sandwich and a coffee to my room."})
    done = c.post("/api/approve", json={"approve": False}).json()
    assert done["status"] == "done" and "REJECTED_BY_GUEST" in done["reply"]
    assert done["snapshot"]["orders"] == []
    assert c.post("/api/approve", json={"approve": True}).status_code == 409   # nothing left to approve


def test_closed_kitchen_is_refused_before_asking(make_client):
    # Together with the breakfast test this proves MOCK_NOW reaches the MCP server subprocess.
    c = make_client(CLOSED)
    r = c.post("/api/chat", json={"text": "Order a veg sandwich and a coffee to my room."}).json()
    assert r["status"] == "done" and "KITCHEN_CLOSED" in r["reply"]
    assert any(e["event"] == "refused_before_approval" for e in r["events"])


def test_limit_demos_stop_the_loop(make_client):
    c = make_client(BREAKFAST)
    r = c.post("/api/limit-demo", json={"kind": "tool"}).json()
    assert "reached its limit of 2 calls" in r["reply"] and r["simulated"] is True
    assert sum(e["event"] == "tool_result" for e in r["events"]) == 2        # only 2 real tool runs
    r = c.post("/api/limit-demo", json={"kind": "model"}).json()
    assert "limit of 3 model calls" in r["reply"]


def test_reset_clears_orders(make_client):
    c = make_client(BREAKFAST)
    c.post("/api/chat", json={"text": "Order a veg sandwich and a coffee to my room."})
    assert len(c.post("/api/approve", json={"approve": True}).json()["snapshot"]["orders"]) == 1
    assert c.post("/api/reset").json()["snapshot"]["orders"] == []
