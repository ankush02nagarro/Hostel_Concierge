import asyncio
import json
import mcp_server
from langchain_core.tools import StructuredTool

from tools import wrap


def test_server_blocks_other_room():
    for fn, kw in ((mcp_server.get_my_booking, {}), ):
        out = json.loads(fn("g1", "305", requested_room="204", **kw))
        assert out["ok"] is False and out["code"] == "BLOCKED"
    out = json.loads(mcp_server.place_order("g1", "305", [{"item_id": "m1", "qty": 1}], requested_room="204", dry_run=True))
    assert out["code"] == "BLOCKED"


def test_model_cannot_override_guest_or_room():
    seen = {}

    async def base_fn(**kw):
        seen.update(kw)
        return json.dumps({"ok": True})

    base = StructuredTool(name="get_my_booking", description="d", coroutine=base_fn, args_schema={
        "type": "object", "required": ["guest_id", "room"],
        "properties": {"guest_id": {"type": "string"}, "room": {"type": "string"}, "requested_room": {"type": "string"}}})
    w = wrap(base)
    assert "guest_id" not in w.args_schema["properties"] and "room" not in w.args_schema["properties"]
    cfg = {"configurable": {"ctx": {"guest_id": "g1", "room": "305"}}}
    # model (or typed text) tries to pass someone else's identity:
    asyncio.run(w.coroutine(config=cfg, guest_id="g2", room="204", requested_room="204"))
    assert seen["guest_id"] == "g1" and seen["room"] == "305"
