"""Sunrise Hostel MCP server: 4 tools (1 basic + 1 approval-gated per specialist).

guest_id / room are supplied by the app (never the model). `requested_room` is the only
model-visible way to name a room, so a request for another room is refused here too.
`dry_run=True` validates and returns a proposal without changing anything; the client
calls it before asking the guest to approve, so invalid actions are refused up front.
"""
import json
import os
from datetime import datetime
from pathlib import Path

from mcp.server.fastmcp import FastMCP
from pydantic import BaseModel

ROOT = Path(__file__).parent
DATA = ROOT / "data"
STATE = ROOT / "out" / "state.json"
mcp = FastMCP("sunrise-hostel")


class OrderLine(BaseModel):
    item_id: str
    qty: int = 1


def _load(name):
    return json.loads((DATA / name).read_text())


def state_path():
    """Mock state file (orders, check-ins). HOSTEL_STATE overrides it, e.g. for tests."""
    return Path(os.environ["HOSTEL_STATE"]) if os.environ.get("HOSTEL_STATE") else STATE


def _state():
    p = state_path()
    if p.exists():
        return json.loads(p.read_text())
    return {"guest_overrides": {}, "orders": [], "bookings": 0}


def _save(s):
    p = state_path()
    p.parent.mkdir(exist_ok=True)
    p.write_text(json.dumps(s, indent=2))


def _now():
    v = os.environ.get("MOCK_NOW")
    return datetime.fromisoformat(v) if v else datetime.now()


def _out(ok, **kw):
    return json.dumps({"ok": ok, **kw})


def _blocked(room, requested):
    if requested and requested.strip() != room:
        return _out(False, code="BLOCKED",
                    message=f"You can only access your own room ({room}). "
                            f"Requests for room {requested.strip()} are not allowed.")
    return None


def _guest(guest_id, room):
    g = next((x for x in _load("guests.json") if x["id"] == guest_id and x["room"] == room), None)
    if not g:
        return None
    return {**g, **_state()["guest_overrides"].get(guest_id, {})}


def _open_meal(now):
    t = now.strftime("%H:%M")
    for meal, h in _load("kitchen_hours.json").items():
        if h["open"] <= t < h["close"]:
            return meal
    return None


def _menu_with_stock():
    ordered = {}
    for o in _state()["orders"]:
        for line in o["items"]:
            ordered[line["item_id"]] = ordered.get(line["item_id"], 0) + line["qty"]
    return [{**m, "stock": max(0, m["stock"] - ordered.get(m["id"], 0))} for m in _load("menu.json")]


@mcp.tool()
def get_my_booking(guest_id: str, room: str, requested_room: str = "") -> str:
    """Show the logged-in guest's own booking: room, check-in date, checkout date, status.
    Only pass requested_room if the guest named a specific room."""
    b = _blocked(room, requested_room)
    if b:
        return b
    g = _guest(guest_id, room)
    if not g:
        return _out(False, code="BOOKING_NOT_FOUND", message="No booking found for this guest.")
    return _out(True, booking={k: g[k] for k in ("name", "room", "check_in", "checkout", "status")
                               } | ({"checkout_requested_for": g["checkout_requested_for"]}
                                    if "checkout_requested_for" in g else {}))


@mcp.tool()
def request_booking_action(guest_id: str, room: str, action: str, when: str = "",
                           requested_room: str = "", dry_run: bool = False) -> str:
    """Request a check-in or checkout (action = 'check_in' or 'checkout') for the logged-in guest.
    'when' is the date/time the guest wants, e.g. '2026-12-01 07:00'. Needs guest approval."""
    b = _blocked(room, requested_room)
    if b:
        return b
    g = _guest(guest_id, room)
    if not g:
        return _out(False, code="BOOKING_NOT_FOUND", message="No booking found for this guest.")
    if action not in ("check_in", "checkout"):
        return _out(False, code="MISSING_DETAIL", message="Ask the guest whether they want to check in or check out.")
    if not when.strip():
        return _out(False, code="MISSING_DETAIL", message="Ask the guest for the date and time.")
    today = _now().date()
    status = g["status"]
    if action == "check_in":
        if status != "booked":
            return _out(False, code="NOT_ALLOWED", message=f"Cannot check in: booking status is '{status}'.")
        if today < datetime.fromisoformat(g["check_in"]).date():
            return _out(False, code="NOT_ALLOWED", message=f"Cannot check in yet: check-in opens on {g['check_in']}.")
    else:
        if status != "checked-in":
            return _out(False, code="NOT_ALLOWED", message=f"Cannot check out: booking status is '{status}'.")
    proposal = f"{'Check in' if action == 'check_in' else 'Check out'} room {room} ({g['name']}) at {when}."
    if dry_run:
        return _out(True, proposal=proposal)
    s = _state()
    s["bookings"] += 1
    ref = f"BK-{1000 + s['bookings']}"
    if action == "check_in":
        s["guest_overrides"][guest_id] = {"status": "checked-in"}
    else:
        s["guest_overrides"][guest_id] = {"checkout_requested_for": when}
    _save(s)
    return _out(True, code="DONE", reference=ref, message=f"Confirmed: {proposal}")


@mcp.tool()
def get_menu_status() -> str:
    """Show the menu (price, allergens, current stock) and whether the kitchen is open now, with hours."""
    now = _now()
    meal = _open_meal(now)
    return _out(True, now=now.strftime("%Y-%m-%d %H:%M"), kitchen_open=meal is not None,
                current_meal=meal, hours=_load("kitchen_hours.json"), menu=_menu_with_stock())


@mcp.tool()
def place_order(guest_id: str, room: str, items: list[OrderLine],
                requested_room: str = "", dry_run: bool = False) -> str:
    """Place a kitchen order to the logged-in guest's room. items = [{item_id, qty}] using ids from
    the menu. Refused if the kitchen is closed or an item is out of stock. Needs guest approval."""
    b = _blocked(room, requested_room)
    if b:
        return b
    g = _guest(guest_id, room)
    if not g:
        return _out(False, code="BOOKING_NOT_FOUND", message="No booking found for this guest.")
    if g["status"] != "checked-in":
        return _out(False, code="NOT_ALLOWED", message=f"Orders are only for checked-in guests (status: '{g['status']}').")
    now = _now()
    if _open_meal(now) is None:
        return _out(False, code="KITCHEN_CLOSED", message="The kitchen is closed right now.",
                    hours=_load("kitchen_hours.json"))
    if not items:
        return _out(False, code="MISSING_DETAIL", message="Ask the guest what they want to order.")
    menu = {m["id"]: m for m in _menu_with_stock()}
    lines, total = [], 0
    for it in items:
        it = it if isinstance(it, dict) else it.model_dump()
        m = menu.get(it["item_id"])
        if not m:
            return _out(False, code="UNKNOWN_ITEM", message=f"Unknown menu item '{it['item_id']}'.")
        if it["qty"] < 1:
            return _out(False, code="MISSING_DETAIL", message="Quantity must be at least 1.")
        if m["stock"] < it["qty"]:
            return _out(False, code="OUT_OF_STOCK",
                        message=f"{m['name']} is out of stock" if m["stock"] == 0 else
                                f"Only {m['stock']} {m['name']} left, you asked for {it['qty']}.")
        total += m["price"] * it["qty"]
        al = f" [contains: {', '.join(m['allergens'])}]" if m["allergens"] else ""
        lines.append(f"{it['qty']} x {m['name']}{al}")
    proposal = f"Order to room {room}: " + "; ".join(lines) + f". Total: {total}."
    if dry_run:
        return _out(True, proposal=proposal)
    s = _state()
    s["orders"].append({"room": room, "guest_id": guest_id, "items": [
        {"item_id": (i["item_id"] if isinstance(i, dict) else i.item_id),
         "qty": (i["qty"] if isinstance(i, dict) else i.qty)} for i in items]})
    ref = f"ORD-{2000 + len(s['orders'])}"
    _save(s)
    return _out(True, code="DONE", reference=ref, message=f"Confirmed: {proposal}")


if __name__ == "__main__":
    mcp.run()
