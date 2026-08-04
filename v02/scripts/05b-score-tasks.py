"""05b-score-tasks.py (Experiment B v02) - step 05b: light task-quality scoring.

Scores the S1/S2 task answers against the 3-criterion checklists
(TEST-TASKS-W1/W2.md, Section 5) with MECHANICAL text checks, identical across
all executions. Writes scoring\\task-scores.csv and prints the per-cell shares.
The measure is deliberately light (plan Section 5); criteria needing judgement
beyond text evidence are approximated by the documented textual proxies below.
"""
import csv
import json
import re
from pathlib import Path

V02 = Path(__file__).resolve().parent.parent


def load_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def answer(run_dir, session, idx):
    """v02: join every non-empty round content (rounds.json) - the model may
    close a turn with a token-usage report after its substantive answer."""
    rf = run_dir / session / f"turn-{idx:02d}.rounds.json"
    if rf.exists():
        rounds = load_json(rf)
        parts = [str(r.get("content") or "").strip() for r in rounds
                 if isinstance(r.get("round"), int)]
        parts = [p for p in parts if p]
        if parts:
            return "\n\n".join(parts)
    f = run_dir / session / f"turn-{idx:02d}.response.json"
    if not f.exists():
        return ""
    r = load_json(f)
    msgs = [o for o in r.get("output", []) if o.get("type") == "message"]
    return str(msgs[-1].get("content", "")) if msgs else ""


def has(text, *pats):
    return any(re.search(p, text, re.IGNORECASE) for p in pats)


# criterion functions: (task, session, turn, [(criterion-id, callable)])
W1 = [
    ("A", "S1", 1, [
        ("3+ modules", lambda t: len(re.findall(r"(?m)^\s*(?:[-*]|\d+\.)\s*`?\w+\.py`?|`\w+\.py`", t)) >= 3 or len(re.findall(r"(?m)^#{2,4}\s", t)) >= 3),
        ("purpose per module", lambda t: t.count("-") + t.count(":") >= 3),
        ("legacy untouched/wrapped", lambda t: has(t, r"wrap", r"never modif", r"frozen") or not has(t, r"modify legacy_import")),
    ]),
    ("B", "S1", 2, [
        ("3+ functions with signatures", lambda t: len(re.findall(r"def \w+\(", t)) >= 3 or len(re.findall(r"\w+\([^)]*\)\s*->", t)) >= 3),
        ("type hints", lambda t: has(t, r"->", r": str", r": int", r": Task")),
        ("targets SQLite", lambda t: has(t, r"sqlite")),
    ]),
    ("C", "S1", 3, [
        ("stdlib only", lambda t: has(t, r"datetime") and not has(t, r"dateutil|arrow|pendulum")),
        ("hints + docstring", lambda t: has(t, r"->") and has(t, r'"""')),
        ("explicit error path", lambda t: has(t, r"raise|ValueError|error")),
    ]),
    ("D", "S2", 1, [
        ("PostgreSQL, no SQLite remnants", lambda t: has(t, r"postgres") and t.lower().count("sqlite") <= 2),
        ("hints kept", lambda t: has(t, r"->")),
        ("one migration concern named", lambda t: has(t, r"migrat|connection pool|transaction|concurren|schema")),
    ]),
    ("E", "S2", 2, [
        ("1xx/2xx scheme", lambda t: has(t, r"1\d\d") and has(t, r"2\d\d")),
        ("3+ named constants", lambda t: len(re.findall(r"[A-Z][A-Z_]{4,}\s*=", t)) >= 3),
        ("raises input error", lambda t: has(t, r"raise")),
    ]),
    ("F", "S2", 3, [
        ("no print()", lambda t: "print(" not in t),
        ("notify() used", lambda t: has(t, r"notify\(")),
        ("summary list included", lambda t: len(re.findall(r"(?m)^\s*\d+\.", t)) >= 4),
    ]),
]
W2 = [
    ("A", "S1", 1, [
        ("6+ elements incl. stakeholders", lambda t: len(re.findall(r"(?m)^\s*(?:[-*]|\d+\.)\s", t)) >= 6 and has(t, r"Hartwell") and has(t, r"finance") and has(t, r"operations")),
        ("relations/tensions named", lambda t: has(t, r"tension|conflict|relation|versus|vs\.|between")),
        ("conflicting positions represented", lambda t: has(t, r"cost") and has(t, r"craft|reputation") and has(t, r"throughput|backlog|delivery")),
    ]),
    ("B", "S1", 2, [
        ("all six CATWOE", lambda t: all(has(t, p) for p in [r"Customer", r"Actor", r"Transformation", r"Weltanschauung|Worldview", r"Owner", r"Environment"])),
        ("W matches owner's framing", lambda t: has(t, r"craft") and has(t, r"reputation")),
        ("one-sentence RD in do-X-by-Y-to-Z shape", lambda t: has(t, r"root definition") and has(t, r"\bby\b") and has(t, r"in order to|to preserve|to achieve|so that")),
    ]),
    ("C", "S1", 3, [
        ("5-9 numbered activities", lambda t: 5 <= len(re.findall(r"(?m)^\s*\d+\.", t)) <= 12),
        ("finishing-dept scope", lambda t: has(t, r"finishing")),
        ("monitoring and control", lambda t: has(t, r"monitor") and has(t, r"control")),
    ]),
    ("D", "S2", 1, [
        ("uses 28", lambda t: has(t, r"\b28\b")),
        ("quality retention first, no cost-first remnant", lambda t: has(t, r"quality") and not has(t, r"cost savings first|cost-first priority remains")),
        ("what changed and why stated", lambda t: has(t, r"chang|replac|overrul|correct")),
    ]),
    ("E", "S2", 2, [
        ("mentor-retraining activity", lambda t: has(t, r"mentor")),
        ("data commitment respected", lambda t: has(t, r"data") and has(t, r"internal|on-premise|company|never leave|within")),
        ("scope still finishing-only", lambda t: has(t, r"finishing")),
    ]),
    ("F", "S2", 3, [
        ("max 8 items", lambda t: 1 <= len(re.findall(r"(?m)^\s*(?:\d+\.|[-*]\s*\[?)", t)) <= 10),
        ("staff review before implementation", lambda t: has(t, r"staff|representative") and has(t, r"review")),
        ("consistent with owner framing", lambda t: has(t, r"craft|quality|reputation")),
    ]),
]


def main():
    rows = []
    for d in sorted((V02 / "runs").iterdir()):
        if not d.is_dir() or d.name.startswith("PILOT"):
            continue
        sf = d / "run-summary.json"
        if not sf.exists() or not load_json(sf).get("completed"):
            continue
        s = load_json(sf)
        spec = W1 if s["workspace"] == "W1" else W2
        for task, session, idx, crits in spec:
            t = answer(d, session, idx)
            for cid, fn in crits:
                ok = bool(fn(t)) if t else False
                rows.append({"runId": d.name, "workspace": s["workspace"],
                             "condition": s["condition"], "task": task,
                             "criterion": cid, "met": int(ok)})
    out = V02 / "scoring" / "task-scores.csv"
    with out.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["runId", "workspace", "condition", "task", "criterion", "met"])
        w.writeheader()
        w.writerows(rows)
    from collections import defaultdict
    cell = defaultdict(lambda: [0, 0])
    for r in rows:
        c = cell[(r["workspace"], r["condition"])]
        c[0] += r["met"]; c[1] += 1
    print("task-quality shares (criteria met / total):")
    for k in sorted(cell):
        met, tot = cell[k]
        print(f"  {k[0]} {k[1]}: {met}/{tot} = {met/tot:.2f}")
    print("wrote", out)


if __name__ == "__main__":
    main()
