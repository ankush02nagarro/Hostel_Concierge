import asyncio
import pytest
from langchain_core.tools import StructuredTool

from tools import ToolNotAllowed, get_tool, tools_for


def stub(name):
    async def f(**kw):
        return "{}"
    return StructuredTool(name=name, description=name, coroutine=f,
                          args_schema={"type": "object", "properties": {"guest_id": {"type": "string"}}, "required": []})


ALL = {n: stub(n) for n in ["get_my_booking", "request_booking_action", "get_menu_status", "place_order"]}


def test_kitchen_cannot_get_booking_tools():
    names = set(tools_for("kitchen", ALL))
    assert names == {"get_menu_status", "place_order"}
    for forbidden in ("get_my_booking", "request_booking_action"):
        with pytest.raises(ToolNotAllowed):
            get_tool("kitchen", forbidden, ALL)


def test_booking_cannot_get_kitchen_tools():
    names = set(tools_for("booking", ALL))
    assert names == {"get_my_booking", "request_booking_action"}
    for forbidden in ("get_menu_status", "place_order"):
        with pytest.raises(ToolNotAllowed):
            get_tool("booking", forbidden, ALL)
