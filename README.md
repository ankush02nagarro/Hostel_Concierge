# Sunrise Hostel Concierge (LangGraph, orchestrator + 2 specialists over MCP)

All data is mock. Repo: <https://github.com/ankush02nagarro/Hostel_Concierge>

![Web UI: R3 approval, R5 with both specialists, and a limit stopping a loop](docs/screenshots/ui-demo-r3-r5-limit.png)

*The demo UI: the R3 order waits for approval, R5 uses both specialists, and the limit demo stops a looping model.*

## Demo Video

▶ **[Watch the demo video](https://nagarro-my.sharepoint.com/:v:/p/ankush02/IQAW85r_JC5qTJf4CivKNN3qAYDSK3MvGIs-JiFAVy8BtFk?e=kZIqjF)** — 3 to 4 min: R3 with approval, R5 with both specialists, and a limit stopping a loop (a Nagarro account may be required to view it).

## Deliverables
| Deliverable | Where |
|---|---|
| Working code and README | this repo, start at [`orchestrator.py`](orchestrator.py), [`tools.py`](tools.py), [`mcp_server.py`](mcp_server.py), [`config.py`](config.py) |
| Mock data files | [`data/guests.json`](data/guests.json), [`data/menu.json`](data/menu.json), [`data/kitchen_hours.json`](data/kitchen_hours.json) |
| Output for the reference prompts R1 to R7 (traces) | [`docs/reference_run.md`](docs/reference_run.md) |
| Screenshot of the demo UI | [`docs/screenshots/ui-demo-r3-r5-limit.png`](docs/screenshots/ui-demo-r3-r5-limit.png) |
| Design note (1 page) | [`docs/DESIGN_NOTE.md`](docs/DESIGN_NOTE.md) |
| Demo video (3 to 4 min: R3 with approval, R5 with both specialists, a limit stopping a loop) | [Watch the demo video](https://nagarro-my.sharepoint.com/:v:/p/ankush02/IQAW85r_JC5qTJf4CivKNN3qAYDSK3MvGIs-JiFAVy8BtFk?e=kZIqjF) |

## Setup
Needs Python 3.11+ (async context propagation for approval pauses).

Windows PowerShell:

    python -m venv .venv
    .venv\Scripts\python.exe -m pip install -r requirements.txt
    copy .env.example .env        # then put your Groq key in .env (git-ignored)

macOS / Linux:

    python -m venv .venv && source .venv/bin/activate
    pip install -r requirements.txt
    cp .env.example .env          # then put your Groq key in .env (git-ignored)

`.env` defaults: `LLM_PROVIDER=groq`, `LLM_MODEL=openai/gpt-oss-120b`, `GROQ_API_KEY=...`. Optional:
`LLM_BASE_URL=<url>` for any OpenAI-compatible endpoint (use `LLM_PROVIDER=openai`), and
`MOCK_NOW=2026-11-30T08:30:00` for a fixed clock (the kitchen is open 07:00-10:30, and "tomorrow" is the
guest's checkout day).

## Web UI (for the demo video)
    python ui_server.py --mock-now 2026-11-30T08:30:00     # opens http://127.0.0.1:8000
Chat with approve/reject buttons, the R1-R7 reference prompts as one-click buttons, live booking and kitchen
panels, and a live agent-activity trace (delegations, tool calls, approvals, limits). "Limit demo" buttons run a
stand-in model that loops forever against the real tools and limits; "Reset demo" starts a new conversation and
clears mock orders. Every page load starts a fresh demo. Same graph as `main.py`, see `ui_server.py`. On Windows
without activating the venv, use `.venv\Scripts\python.exe ui_server.py ...`.

## Run
    python main.py                           # interactive, logged in as g1 (room 305)
    python main.py --reference --auto approve   # runs R1-R7, writes out/reference_run.md + out/trace.jsonl
    python report.py                         # turns that run into docs/reference_run.md
    TRACE=1 python main.py                   # also print trace lines live
    pytest                                   # allow-list, limits, context, server-rule and UI tests (no LLM needed)

Delete `out/state.json` to reset mock state (orders, check-ins).

## Where each requirement lives
| Requirement | File |
|---|---|
| MCP server, 4 tools (1 basic + 1 gated per specialist) | `mcp_server.py` |
| Specialists load tools as MCP clients | `tools.load_mcp_tools` |
| Specialists as tools for the orchestrator | `orchestrator.py` (`ask_booking`, `ask_kitchen`) |
| Limits (model calls + per-tool calls, every agent) | `config.LIMITS`, `loop.run_loop`, `orchestrator.agent/tools_node` |
| Allow-lists in code + test | `config.ALLOWLISTS`, `tools.tools_for`, `tests/test_allowlist.py` |
| Approval in code, config-driven, pauses whole conversation | `config.APPROVAL_TOOLS`, `tools.wrap` (`interrupt`), `main.py` / `ui_server.py` (resume) |
| Short-term memory | `MemorySaver` + `thread_id` in `main.py` and `ui_server.py` |
| Extra credit: context object | `config["configurable"]["ctx"]`, `tools.wrap`, `tests/test_context.py` |

## Notes
- Approval flow: `wrap` first calls the tool with `dry_run=True` (validates, no side effects). Invalid actions
  (closed kitchen, out of stock, wrong status) are refused *before* the guest is asked. Valid ones call
  `interrupt(...)`, which bubbles through the specialist and orchestrator; `main.py` and `ui_server.py` collect the
  decision and resume with `Command(resume=...)`.
- On resume LangGraph re-runs the interrupted `tools` node, so the specialist's earlier (read-only) model calls
  are replayed once. Nothing mutating happens before approval, so this is safe. The UI and `report.py` hide the
  replayed trace lines.
- `MOCK_NOW` (and `HOSTEL_STATE`) are forwarded explicitly to the MCP server subprocess in `tools.load_mcp_tools`,
  because the MCP stdio client only passes a small allow-list of environment variables to it.
- `guest_id`, `room`, `dry_run` are stripped from tool schemas shown to the model and injected from app context.
  A request for another room (R6) is delegated and refused by the tool with `BLOCKED`, not just by the prompt.
