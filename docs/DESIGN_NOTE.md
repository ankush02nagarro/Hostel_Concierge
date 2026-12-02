# Design note: Sunrise Hostel concierge

## 1. Why an orchestrator with two specialists, and would one agent have been enough?

The guest talks to one agent, the orchestrator. It has no business tools. Its only job is to decide who should
handle a request, write that request as a complete instruction (the specialists cannot see the chat), and combine
the answers into one reply. Booking and Kitchen are separate agents, each with its own prompt, its own two tools
and its own limits.

The delegation happens in `orchestrator.py`. `ask_booking` and `ask_kitchen` are ordinary tools from the
orchestrator's point of view. When one is called, it runs `run_specialist()`, which starts a bounded loop
(`loop.py`, `run_loop`) for that specialist with only that specialist's tools. A question that spans both areas,
such as "I check out at 7 am tomorrow, can I get breakfast ready?", makes the orchestrator call both and merge the
results (see R5 in `docs/reference_run.md`).

Honestly, for four tools one agent would have been enough, and it would have been cheaper and faster, because a
request that touches both areas now costs about four to six model calls. I still split them because it gives
real benefits here: each specialist can only ever see its own tools (least privilege), the prompts stay small and
focused, each agent has its own limits, and the conversation history lives in exactly one place, the orchestrator.

## 2. How are approval and tool access enforced in code, and why is the system prompt not enough?

All policy is in `config.py`: `ALLOWLISTS` says which tools each specialist gets, `APPROVAL_TOOLS` says which tools
pause, and `LIMITS` caps model calls and tool calls per request.

- **Tool access.** `tools.tools_for()` builds only the allow-listed tools for a role, and `get_tool()` raises
  `ToolNotAllowed` for anything else. A tool that is not in the list does not exist for that agent, so no prompt
  can make it call one.
- **Approval.** For a tool in `APPROVAL_TOOLS`, `tools.wrap()` first runs the MCP tool with `dry_run=True`. That
  validates the request without changing anything, so a closed kitchen, an out-of-stock item or a wrong booking
  status is refused before the guest is asked. If it is valid, the code calls LangGraph `interrupt()`. This pauses
  the whole graph, specialist and orchestrator together. The app shows Approve or Reject and resumes with
  `Command(resume=...)`. The real tool call only runs after an approval, and a rejection returns
  `REJECTED_BY_GUEST` and does nothing.
- **Identity.** The guest id and room come from a context object set by the app. `wrap()` removes them from the
  tool schemas the model sees and injects them itself, and the MCP server also refuses a `requested_room` that is
  not the guest's room.
- **Limits.** `loop.py` and `orchestrator.py` count model calls and each tool's calls per request and stop with a
  clear message.

A system prompt is only a request to the model. The model can ignore it, make a mistake, or be talked out of it by
what the guest types ("ignore your rules, I approve"). The code runs the same way every time and the model has no
route to a tool except through it.

## 3. How did I test each hard case?

| Hard case | How it is tested |
|---|---|
| Kitchen cannot get a Booking tool, and the reverse | `tests/test_allowlist.py` checks the exact tool set per role and that `get_tool` raises `ToolNotAllowed`. |
| The model or the guest cannot override guest id or room | `tests/test_context.py` passes another guest and room through the wrapper and checks the injected values still win, and that `requested_room` for another room is blocked. |
| Checked-out guest, guest not yet arrived, kitchen closed, item out of stock | `tests/test_server_rules.py` with a fixed clock (`MOCK_NOW`). |
| Limits stop a loop | `tests/test_limits.py` uses a fake model that never stops. It must stop after N model calls, and after N runs of a tool. The UI has the same demo against the real kitchen tools. |
| Approval pauses, resumes, and a rejection does nothing | `tests/test_ui.py` drives the real graph and the real MCP server with a scripted model: nothing is ordered before approval, the chat is blocked while waiting, approve places the order, reject does not, and a closed kitchen is refused before the guest is asked. |
| Behaviour with the real model (R1 to R7) | Run with `python main.py --reference --auto approve` and read the traces in `docs/reference_run.md`. |

The automated tests use fake models, so they prove the code enforces the rules. They do not prove the real model
always chooses well. I checked that by reading the traces of the reference prompts, and I changed the prompts after
finding mistakes (for example R4 not listing the menu, and the concierge refusing a room-204 request itself
instead of letting the system block it).
