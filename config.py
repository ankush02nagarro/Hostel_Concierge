"""Single place for policy: which tools need approval, who may use what, and the limits."""

# Tools that pause for human approval (enforced in tools.wrap, not in prompts).
APPROVAL_TOOLS = {"request_booking_action", "place_order"}

# Tool allow-lists per specialist. A specialist is only ever *given* these.
ALLOWLISTS = {
    "booking": ("get_my_booking", "request_booking_action"),
    "kitchen": ("get_menu_status", "place_order"),
}

# Arguments injected from the app context; hidden from the model's tool schema.
HIDDEN_ARGS = ("guest_id", "room", "dry_run")

# Per-request caps. "tool_calls" covers every tool an agent has, specialists included.
LIMITS = {
    "orchestrator": {"model_calls": 6, "tool_calls": {"ask_booking": 2, "ask_kitchen": 2}},
    "booking":      {"model_calls": 4, "tool_calls": {"get_my_booking": 2, "request_booking_action": 1}},
    "kitchen":      {"model_calls": 4, "tool_calls": {"get_menu_status": 2, "place_order": 1}},
}
