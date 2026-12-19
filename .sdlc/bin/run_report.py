"""What happened in this run, and was it worth it? Cost and time per agent and per task, how often work was sent
back, how often it needed you, and the problems that cost the most — each with what to change.

  python .sdlc/bin/run_report.py            the report, as text
  python .sdlc/bin/run_report.py --json     the same, as JSON (the board's Report tab and the benchmark use this)

Everything comes from what the run already records: the board (tasks, events, messages), the gate log
(.sdlc/audit.jsonl) and Claude Code's own session records (cost, failed tool calls).
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from board import Board, main_repo_root  # noqa: E402

DENIED = re.compile(r"permission|not allowed|denied|requires approval|was blocked|blocked by|disallowed", re.I)

# label → (what it means, what to change). Order = how much a person can do about it.
LABELS = {
    "escalated": ("Escalated to you", "A task the team could not finish alone. Read why on the task, then make the "
                                      "spec or plan clearer for that kind of work."),
    "qa_failed": ("QA sent work back", "Read what QA reported. If the same thing fails again and again, add it to the "
                                       "spec's acceptance criteria so developers build it right the first time."),
    "no_finish": ("Agent stopped without finishing", "The task was too big or unclear for one run. Split it in the "
                                                     "plan, or give it more time (team.run_timeout_minutes)."),
    "run_error": ("Agent run failed", "Usually setup: a missing tool, sign-in, or a command that does not exist. The "
                                      "error is on the task."),
    "denied": ("Tool blocked by permissions", "The agent tried something it is not allowed to. Allow it in Claude "
                                              "Code's settings if it is safe, or use sandbox mode."),
    "repeated": ("Same failing command, again and again", "The agent was stuck in a loop. Put the right command in "
                                                          "sdlc.yaml (commands.test / commands.start) or the spec."),
    "help": ("Asked a teammate for help", "Fine once in a while. Often on the same kind of task means the plan "
                                          "leaves out how the pieces fit."),
    "verify_failed": ("Tests failed after merging", "Two tasks worked alone but not together. Order them "
                                                    "(depends_on) in the plan."),
}


def _ts(s: str | None) -> float:
    try:
        return datetime.strptime(s or "", "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc).timestamp()
    except ValueError:
        return 0.0


def _since(root: Path, b: Board) -> float:
    since = _ts(b.meta().get("created_at")) - 3600 if b.meta().get("created_at") else time.time() - 24 * 3600
    try:  # a benchmark reset (or anything that restarts work here) counts from that moment
        since = max(since, float((root / ".sdlc" / "state" / "cost-since").read_text().strip()))
    except (OSError, ValueError):
        pass
    return since


def build(root: Path, b: Board | None = None, cost: dict | None = None) -> dict:
    b = b or Board(root / ".sdlc" / "state" / "board.db")
    since = _since(root, b)
    with b.conn() as c:
        items = [dict(r) for r in c.execute("SELECT * FROM items")]
        events = [dict(r) for r in c.execute("SELECT * FROM events WHERE ts >= ? ORDER BY id",
                                              (datetime.fromtimestamp(since, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),))]
        messages = [dict(r) for r in c.execute("SELECT * FROM messages")]
        agents = [dict(r) for r in c.execute("SELECT * FROM agents")]
    tasks = [i for i in items if i["type"] == "task"]
    calls, errors = [], []
    try:
        import cost_report
        calls = cost_report.collect(root, since)
        errors = cost_report.tool_errors(root, since)
        if cost is None:  # on the board this comes with the lead's assignments; here, from what each session says
            cost = {**cost_report.summary(calls), "tasks": cost_report.by_task(calls, [])}
    except Exception:
        cost = cost or {}

    # --- problems
    found: dict[str, list] = {k: [] for k in LABELS}
    for e in events:
        t, k = e.get("text") or "", e.get("kind")
        ex = {"key": e.get("item_key"), "agent": e.get("actor"), "text": t[:200], "ts": e.get("ts")}
        if k == "qa" and t.startswith("FAIL"):
            found["qa_failed"].append(ex)
        elif k == "status" and t.startswith("stuck:"):
            found["escalated"].append(ex)
        elif k == "system" and " run error:" in t:
            found["run_error"].append(ex)
        elif k == "system" and re.search(r"stopped without submitting|gave no verdict|stopped before finishing|"
                                         r"stopped without design-ready", t):
            found["no_finish"].append(ex)
        elif k == "help":
            found["help"].append(ex)
        elif k == "system" and t.startswith("integration verify: FAIL"):
            found["verify_failed"].append(ex)
    stuck = {x["key"] for x in found["escalated"]}
    for k in b.meta().get("escalated") or []:  # escalated before this board kept a "stuck:" event
        if k not in stuck:
            t = next((i for i in items if i["key"] == k), None)
            found["escalated"].append({"key": k, "agent": "lead", "text": (t or {}).get("title", "")[:200], "ts": None})
    seen_cmd: dict[tuple, list] = {}
    for x in errors:
        ex = {"key": (x.get("keys") or [None])[0], "agent": x["agent"], "text": f"{x['tool']}: {x['arg'] or x['text']}"[:200],
              "ts": datetime.fromtimestamp(x["ts"], timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}
        if DENIED.search(x["text"]):
            found["denied"].append(ex)
        if x["tool"] == "Bash" and x["arg"]:
            seen_cmd.setdefault((x["agent"], x["arg"]), []).append(ex)
    for (agent, cmd), exs in seen_cmd.items():
        if len(exs) >= 3:
            found["repeated"].append({**exs[-1], "text": f"{len(exs)}× {cmd}"[:200]})
    problems = [{"id": k, "label": LABELS[k][0], "hint": LABELS[k][1], "count": len(v), "examples": v[-3:]}
                for k, v in found.items() if v]
    problems.sort(key=lambda p: -p["count"])

    # --- per task: cost, minutes from first assignment to done, rounds
    per_task_cost = (cost or {}).get("tasks") or {}
    first: dict[str, float] = {}
    last: dict[str, float] = {}
    touched: dict[str, float] = {}
    for e in events:
        if e.get("item_key"):
            ts = _ts(e["ts"])
            touched[e["item_key"]] = ts
            if e["kind"] == "assign" or (e["kind"] == "status" and "In Progress" in (e["text"] or "")):
                first.setdefault(e["item_key"], ts)
            if e["kind"] == "status" and (e["text"] or "").endswith("Done"):
                last[e["item_key"]] = ts
    qa_fails = {}
    for p in found["qa_failed"]:
        qa_fails[p["key"]] = qa_fails.get(p["key"], 0) + 1
    rows = []
    for t in tasks:
        k = t["key"]
        end = last.get(k) or touched.get(k) or 0  # not done yet: up to its latest step
        mins = (end - first[k]) / 60 if k in first and end > first[k] else None
        rows.append({"key": k, "title": t["title"], "assignee": t.get("assignee"), "status": t["status"],
                     "cost": round(float(per_task_cost.get(k, 0) or 0), 4), "minutes": round(mins, 1) if mins else None,
                     "qa_fails": qa_fails.get(k, 0), "escalated": any(p["key"] == k for p in found["escalated"])})
    rows.sort(key=lambda r: -r["cost"])

    # --- you: what a person had to do
    gates_you, gates_auto = 0, 0
    try:
        for ln in (root / ".sdlc" / "audit.jsonl").read_text(encoding="utf-8").splitlines():
            d = json.loads(ln)
            if d.get("event") != "gate" or _ts(d.get("ts")) < since:
                continue
            if str(d.get("by") or "").startswith("YOLO"):  # gate.auto: YOLO or auto_approve for that gate
                gates_auto += 1
            else:                                          # a person approved, asked for changes or resumed
                gates_you += 1
    except (OSError, ValueError):
        pass
    you_msgs = [m for m in messages if m["sender"] == "human" and _ts(m["ts"]) >= since]
    answers = [m for m in messages if m["recipient"] == "human" and _ts(m["ts"]) >= since]

    # --- agents
    by_agent = (cost or {}).get("agents") or {}
    ags = []
    for a in agents:
        if a["name"] in ("human",):
            continue
        done = sum(1 for t in tasks if t.get("assignee") == a["name"] and t["status"] == "done")
        ags.append({"name": a["name"], "role": a.get("role"), "cost": round(float(by_agent.get(a["name"], a.get("cost") or 0)), 4),
                    "runs": a.get("runs") or 0, "tasks_done": done})
    if "lead" in by_agent and not any(x["name"] == "lead" for x in ags):
        ags.append({"name": "lead", "role": "lead", "cost": round(by_agent["lead"], 4), "runs": None, "tasks_done": None})
    ags.sort(key=lambda x: -x["cost"])

    stamps = [_ts(e["ts"]) for e in events if _ts(e["ts"])]
    stamps += [calls[0]["ts"], calls[-1]["ts"]] if calls else []
    t0, t1 = (min(stamps), max(stamps)) if stamps else (since, since)
    done = sum(1 for t in tasks if t["status"] == "done")
    first_pass = sum(1 for t in tasks if t["status"] == "done" and not qa_fails.get(t["key"]))
    return {
        "change": b.meta().get("change"), "status": b.meta().get("status"),
        "summary": {
            "tasks": len(tasks), "done": done,
            "cost": round(max(float((cost or {}).get("total") or 0), sum(a["cost"] for a in ags)), 4),
            "minutes": round((t1 - t0) / 60, 1) if t1 > t0 else 0,
            "first_pass": first_pass, "sent_back": len(found["qa_failed"]),
            "retries": len(found["no_finish"]) + len(found["run_error"]),
            "your_approvals": gates_you, "auto_approvals": gates_auto, "your_messages": len(you_msgs),
            "answers_to_you": len(answers), "escalated": len(found["escalated"]),
            "models": {k: round(v, 4) for k, v in ((cost or {}).get("models") or {}).items()},
        },
        "agents": ags, "tasks": rows, "problems": problems,
    }


def text(r: dict) -> str:
    s = r["summary"]
    out = [f"Run report — {r.get('change') or 'this run'} ({r.get('status') or '?'})",
           f"  {s['done']}/{s['tasks']} tasks done · ${s['cost']:.2f} · {s['minutes']:.0f} min",
           f"  right first time: {s['first_pass']}/{s['done'] or 0} · sent back by QA: {s['sent_back']} · "
           f"retries: {s['retries']} · escalated: {s['escalated']}",
           f"  needed you: {s['your_approvals']} approvals, {s['your_messages']} messages "
           f"(approved by itself: {s['auto_approvals']})", "", "Cost by agent:"]
    out += [f"  {a['name']:12} ${a['cost']:.2f}" + (f" · {a['tasks_done']} done" if a.get("tasks_done") else "")
            for a in r["agents"]]
    out += ["", "Most expensive tasks:"]
    out += [f"  {t['key']:6} ${t['cost']:.2f} · {t['minutes'] or '-'} min · QA fails {t['qa_fails']} · {t['title'][:60]}"
            for t in r["tasks"][:5]]
    out += ["", "Problems:" if r["problems"] else "Problems: none"]
    for p in r["problems"]:
        out.append(f"  {p['count']}× {p['label']} — {p['hint']}")
        out += [f"      {e.get('key') or ''} {e.get('agent') or ''}: {e['text']}" for e in p["examples"]]
    return "\n".join(out)


def main() -> None:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    root = main_repo_root()
    if not (root / ".sdlc" / "state" / "board.db").exists():
        sys.exit("no board in this folder yet (.sdlc/state/board.db): run a team first")
    r = build(root)
    print(json.dumps(r, indent=2) if a.json else text(r))


if __name__ == "__main__":
    main()
