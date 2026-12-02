# Sunrise Hostel Concierge (LangGraph, orchestrator + 2 specialists over MCP)

All data is mock. Needs Python 3.11+ (async context propagation for approval pauses).

## Setup
    python -m venv .venv && source .venv/bin/activate
    pip install -r requirements.txt
    cp .env.example .env     # then put your Groq key in .env (git-ignored)
    # .env defaults: LLM_PROVIDER=groq, LLM_MODEL=openai/gpt-oss-120b, GROQ_API_KEY=...
    export LLM_BASE_URL=<url>                # optional: any OpenAI-compatible endpoint (use LLM_PROVIDER=openai)
    export MOCK_NOW=2026-11-30T08:30:00      # optional: fixed clock (kitchen open 07:00-10:30)

## Web UI (for the demo video)
    python ui_server.py --mock-now 2026-12-02T08:30:00     # opens http://127.0.0.1:8000
Chat with approve/reject buttons, the R1-R7 reference prompts as one-click buttons, live booking and kitchen
panels, and a live agent-activity trace (delegations, tool calls, approvals, limits). "Limit demo" buttons run a
stand-in model that loops forever against the real tools and limits; "Reset demo" starts a new conversation and
clears mock orders. Same graph as `main.py`, see `ui_server.py`. On Windows without activating the venv, use
`.venv\Scripts\python.exe ui_server.py ...`.

## Run
    python main.py                           # interactive, logged in as g1 (room 305)
    python main.py --reference --auto approve   # runs R1-R7, writes out/reference_run.md + out/trace.jsonl
    TRACE=1 python main.py                   # also print trace lines live
    pytest                                   # allow-list, limits, context, server-rule tests (no LLM needed)

Delete `out/state.json` to reset mock state (orders, check-ins).

## Where each requirement lives
| Requirement | File |
|---|---|
| MCP server, 4 tools (1 basic + 1 gated per specialist) | `mcp_server.py` |
| Specialists load tools as MCP clients | `tools.load_mcp_tools` |
| Specialists as tools for the orchestrator | `orchestrator.py` (`ask_booking`, `ask_kitchen`) |
| Limits (model calls + per-tool calls, every agent) | `config.LIMITS`, `loop.run_loop`, `orchestrator.agent/tools_node` |
| Allow-lists in code + test | `config.ALLOWLISTS`, `tools.tools_for`, `tests/test_allowlist.py` |
| Approval in code, config-driven, pauses whole conversation | `config.APPROVAL_TOOLS`, `tools.wrap` (`interrupt`), `main.py` (resume) |
| Short-term memory | `MemorySaver` + `thread_id` in `main.py` |
| Extra credit: context object | `config["configurable"]["ctx"]`, `tools.wrap`, `tests/test_context.py` |

## Notes
- Approval flow: `wrap` first calls the tool with `dry_run=True` (validates, no side effects). Invalid actions
  (closed kitchen, out of stock, wrong status) are refused *before* the guest is asked. Valid ones call
  `interrupt(...)`, which bubbles through the specialist and orchestrator; `main.py` collects the decision and
  resumes with `Command(resume=...)`.
- On resume LangGraph re-runs the interrupted `tools` node, so the specialist's earlier (read-only) model calls
  are replayed once. Nothing mutating happens before approval, so this is safe.
- `MOCK_NOW` (and `HOSTEL_STATE`) are forwarded explicitly to the MCP server subprocess in `tools.load_mcp_tools`,
  because the MCP stdio client only passes a small allow-list of environment variables to it.
- `guest_id`, `room`, `dry_run` are stripped from tool schemas shown to the model and injected from app context.
