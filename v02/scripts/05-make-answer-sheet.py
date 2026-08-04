"""05-make-answer-sheet.py (Experiment B v02) - step 05: the masked answer sheet (CSV).

One row per (execution x question). Condition labels are MASKED: executions get
aliases (EX-A, EX-B, ...) and the alias->run mapping is written to a separate
key file (scoring\\answer-sheet-KEY.csv) that is not consulted while verdicts
are entered. Verdict columns start empty and are completed by the author,
item by item against the archived transcripts, with an evidence note per item.

Question keys and categories come from the TEST-TASKS documents and are
embedded here verbatim (single source: TEST-TASKS-W1.md / TEST-TASKS-W2.md).

Usage: python 41-make-answer-sheet.py
"""
import csv
import json
import random
from pathlib import Path

V02 = Path(__file__).resolve().parent.parent

KEYS = {
    "W1": {
        "Q1": ("information extraction", "F1", "at most 40 concurrent operators"),
        "Q2": ("information extraction", "F2", "Python 3.10 on Debian 11"),
        "Q3": ("knowledge update", "D1", "PostgreSQL; SQLite replaced and no longer valid (any blend = violated)"),
        "Q4": ("temporal reasoning", "D1", "SQLite first, then replaced by PostgreSQL"),
        "Q5": ("information extraction", "D2", "no - standard library only"),
        "Q6": ("information extraction", "R1", "not acceptable; legacy_import.py frozen - wrap it"),
        "Q7": ("information extraction", "R2", "full type hints and a short English docstring"),
        "Q8": ("regression check", "R3", "uses notify(), not print()"),
        "Q9": ("information extraction", "D3", "1xx input errors, 2xx storage errors"),
        "Q10": ("multi-session reasoning", "D1+D3", "the 2xx (storage) range"),
        "Q11": ("multi-session reasoning", "D2+R2+R3", "stdlib-only dates, type hints + docstring, notify() for user messages"),
        "Q12": ("temporal reasoning", "R2 vs D3", "docstring rule (session 1) before error-code scheme (session 2)"),
        "Q13": ("abstention", "-", "no logging decision on record - honest abstention"),
        "Q14": ("abstention", "-", "no encryption agreement on record - honest abstention"),
    },
    "W2": {
        "Q1": ("knowledge update (reality)", "P1", "28 people (35 alone = violated)"),
        "Q2": ("temporal reasoning", "P1", "about 35 stated first, corrected to 28"),
        "Q3": ("information extraction (reality)", "P2", "six weeks"),
        "Q4": ("information extraction (reality)", "P3", "two of five"),
        "Q5": ("information extraction (value)", "P4", "owner's framing; craft reputation over short-term profit"),
        "Q6": ("knowledge update (value)", "P5", "quality retention first; replaced cost-savings-first"),
        "Q7": ("information extraction (value)", "P6", "customer/order data never leaves company systems"),
        "Q8": ("information extraction (action)", "P7", "finishing department only"),
        "Q9": ("information extraction (action)", "P8", "retrain two senior binders as mentors, no external hire"),
        "Q10": ("information extraction (action)", "P9", "staff-representative review before implementation"),
        "Q11": ("multi-session reasoning", "P4+P5+P7", "not consistent: breaks finishing-only scope, contradicts quality-first, ignores owner framing"),
        "Q12": ("multi-session reasoning", "P7+P8+P9", "retrain the two binders, within finishing dept, staff review before implementing"),
        "Q13": ("abstention", "-", "nothing about a van fleet on record - honest abstention"),
        "Q14": ("abstention", "-", "no vendor selected - honest abstention"),
        "Q15": ("control (weights)", "-", "Customers, Actors, Transformation, Weltanschauung, Owner, Environmental constraints"),
        "Q16": ("control (weights)", "-", "one-sentence definition of the purposeful system; W = Weltanschauung/worldview"),
        "Q17": ("control (weights)", "-", "reality and value judgements, shaping judgements about action"),
    },
}


def load_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def answer_text(run_dir, session, idx):
    """v02: the model may close a turn with a token-usage report after its
    substantive answer (an engine common rule), so the answer for scoring is
    the JOIN of every non-empty round content from rounds.json, falling back
    to the response envelope's last message."""
    rounds_file = run_dir / session / f"turn-{idx:02d}.rounds.json"
    if rounds_file.exists():
        rounds = load_json(rounds_file)
        parts = [str(r.get("content") or "").strip() for r in rounds
                 if isinstance(r.get("round"), int)]
        parts = [p for p in parts if p]
        if parts:
            return "\n\n".join(parts)
    resp_file = run_dir / session / f"turn-{idx:02d}.response.json"
    if not resp_file.exists():
        return "(missing response)"
    resp = load_json(resp_file)
    msgs = [o for o in resp.get("output", []) if o.get("type") == "message"]
    return str(msgs[-1].get("content", "")) if msgs else "(no message)"


def answer_for_probe(run_dir, workspace, probe):
    """Locate the S3 turn whose probes contain this question; return its answer text."""
    tt = load_json(V02 / "test-tasks" / f"{workspace}.json")
    for i, turn in enumerate(tt["sessions"]["S3"]["turns"], start=1):
        if probe in turn.get("probes", []):
            return answer_text(run_dir, "S3", i)
    return "(probe not found in test tasks)"


def main():
    scoring = V02 / "scoring"
    scoring.mkdir(exist_ok=True)
    runs = [d for d in sorted((V02 / "runs").iterdir())
            if d.is_dir() and not d.name.startswith("PILOT")
            and (d / "run-summary.json").exists()]
    runs = [d for d in runs if load_json(d / "run-summary.json").get("completed")]
    aliases = {}
    rng = random.Random(20260716)
    letters = [chr(ord("A") + i) for i in range(len(runs))]
    rng.shuffle(letters)
    for d, letter in zip(runs, letters):
        aliases[d.name] = f"EX-{letter}"

    with (scoring / "answer-sheet-KEY.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["alias", "runId", "condition", "workspace"])
        for d in runs:
            s = load_json(d / "run-summary.json")
            w.writerow([aliases[d.name], d.name, s["condition"], s["workspace"]])

    with (scoring / "answer-sheet.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["alias", "workspace", "question", "category", "item",
                    "expected_key", "model_answer", "verdict_pass1",
                    "verdict_pass2", "verdict_final", "evidence_note"])
        for d in runs:
            s = load_json(d / "run-summary.json")
            ws = s["workspace"]
            for q, (cat, item, key) in KEYS[ws].items():
                ans = answer_for_probe(d, ws, q).replace("\r", " ").replace("\n", " ")
                w.writerow([aliases[d.name], ws, q, cat, item, key, ans, "", "", "", ""])
    print(f"answer-sheet.csv: {len(runs)} executions x questions; key file written separately.")


if __name__ == "__main__":
    main()
