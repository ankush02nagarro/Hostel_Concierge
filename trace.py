import json
import os
import time
from pathlib import Path

PATH = Path(__file__).parent / "out" / "trace.jsonl"
LABEL = {"v": ""}
LISTENERS = []          # callables(rec) notified on every event (the web UI uses this for its live trace)


def set_label(label):
    LABEL["v"] = label


def log(agent, event, **data):
    rec = {"t": round(time.time(), 2), "run": LABEL["v"], "agent": agent, "event": event, **data}
    PATH.parent.mkdir(exist_ok=True)
    with PATH.open("a") as f:
        f.write(json.dumps(rec, default=str) + "\n")
    for fn in list(LISTENERS):
        fn(rec)
    if os.environ.get("TRACE"):
        print("   ·", agent, event, {k: v for k, v in data.items()})
