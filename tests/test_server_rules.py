import json
import mcp_server as s


def test_checked_out_and_not_arrived_are_refused(monkeypatch):
    monkeypatch.setenv("MOCK_NOW", "2026-11-30T08:30:00")
    out = json.loads(s.request_booking_action("g4", "208", "checkout", "2026-12-01 07:00", dry_run=True))
    assert out["code"] == "NOT_ALLOWED"           # already checked out
    out = json.loads(s.request_booking_action("g3", "112", "check_in", "2026-11-30 14:00", dry_run=True))
    assert out["code"] == "NOT_ALLOWED"           # check-in opens 2026-12-05


def test_kitchen_closed_and_out_of_stock(monkeypatch):
    monkeypatch.setenv("MOCK_NOW", "2026-11-30T11:30:00")
    assert json.loads(s.place_order("g1", "305", [{"item_id": "m1", "qty": 1}], dry_run=True))["code"] == "KITCHEN_CLOSED"
    monkeypatch.setenv("MOCK_NOW", "2026-11-30T08:30:00")
    assert json.loads(s.place_order("g1", "305", [{"item_id": "m6", "qty": 1}], dry_run=True))["code"] == "OUT_OF_STOCK"
    assert json.loads(s.place_order("g1", "305", [{"item_id": "m1", "qty": 1}], dry_run=True))["ok"] is True
