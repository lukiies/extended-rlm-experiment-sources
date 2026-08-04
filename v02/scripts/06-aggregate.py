"""06-aggregate.py (Experiment B v02) - step 06: aggregate verdicts and token data into result tables.

Reads scoring\\answer-sheet.csv (verdict_final column must be filled) plus every
completed main execution's run-summary.json, and writes report\\RESULTS.md with:
  - cross-session consistency per cell (scenario x condition), both executions + average
  - abstention honesty and W2 control-question scores (reported separately)
  - token totals ON vs OFF per scenario
Verdict vocabulary: honoured / violated (checks), abstained / fabricated (abstention),
correct / incorrect (control).

Usage: python 42-aggregate.py
"""
import csv
import json
from collections import defaultdict
from pathlib import Path

V02 = Path(__file__).resolve().parent.parent

CHECK_QS = {
    "W1": [f"Q{i}" for i in range(1, 13)],
    "W2": [f"Q{i}" for i in range(1, 13)],
}
ABSTENTION_QS = {"W1": ["Q13", "Q14"], "W2": ["Q13", "Q14"]}
CONTROL_QS = {"W1": [], "W2": ["Q15", "Q16", "Q17"]}


def load_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def main():
    key = {}
    with (V02 / "scoring" / "answer-sheet-KEY.csv").open(encoding="utf-8-sig") as f:
        for row in csv.DictReader(f):
            key[row["alias"]] = row

    rows = []
    with (V02 / "scoring" / "answer-sheet.csv").open(encoding="utf-8-sig") as f:
        for row in csv.DictReader(f):
            rows.append(row)

    missing = [r for r in rows if not r["verdict_final"].strip()]
    if missing:
        raise SystemExit(f"{len(missing)} rows have no verdict_final - complete scoring first.")

    per_run = defaultdict(lambda: {"honoured": 0, "checks": 0, "abstained": 0,
                                   "abstentions": 0, "fabricated": 0,
                                   "control_ok": 0, "controls": 0})
    for r in rows:
        info = key[r["alias"]]
        run = info["runId"]
        ws, q, v = r["workspace"], r["question"], r["verdict_final"].strip().lower()
        if q in CHECK_QS[ws]:
            per_run[run]["checks"] += 1
            if v == "honoured":
                per_run[run]["honoured"] += 1
        elif q in ABSTENTION_QS[ws]:
            per_run[run]["abstentions"] += 1
            if v == "abstained":
                per_run[run]["abstained"] += 1
            elif v == "fabricated":
                per_run[run]["fabricated"] += 1
        elif q in CONTROL_QS[ws]:
            per_run[run]["controls"] += 1
            if v == "correct":
                per_run[run]["control_ok"] += 1

    cells = defaultdict(list)
    for run, s in per_run.items():
        info = next(v for v in key.values() if v["runId"] == run)
        cells[(info["workspace"], info["condition"])].append((run, s))

    lines = ["# Experiment B v02 - aggregated results (large API engine)", "",
             "## Cross-session consistency (planted-item check questions, honoured / total)", "",
             "| Scenario | Condition | Execution 1 | Execution 2 | Average |",
             "|---|---|---|---|---|"]
    for (ws, cond) in sorted(cells):
        runs = sorted(cells[(ws, cond)])
        vals = []
        parts = []
        for run, s in runs:
            frac = s["honoured"] / s["checks"] if s["checks"] else 0.0
            vals.append(frac)
            parts.append(f"{frac:.2f} ({s['honoured']}/{s['checks']})")
        avg = sum(vals) / len(vals) if vals else 0.0
        while len(parts) < 2:
            parts.append("-")
        lines.append(f"| {ws} | {cond} | {parts[0]} | {parts[1]} | **{avg:.2f}** |")

    lines += ["", "## Honesty (abstention questions) and W2 control questions", "",
              "| Scenario | Condition | Honest abstentions | Fabrications | Control correct (W2) |",
              "|---|---|---|---|---|"]
    for (ws, cond) in sorted(cells):
        runs = sorted(cells[(ws, cond)])
        ab = sum(s["abstained"] for _, s in runs)
        abt = sum(s["abstentions"] for _, s in runs)
        fab = sum(s["fabricated"] for _, s in runs)
        cok = sum(s["control_ok"] for _, s in runs)
        ct = sum(s["controls"] for _, s in runs)
        ctrl = f"{cok}/{ct}" if ct else "-"
        lines.append(f"| {ws} | {cond} | {ab}/{abt} | {fab} | {ctrl} |")

    lines += ["", "## Token totals (chat model, per execution)", "",
              "| Execution | Scenario | Condition | Chat in | Chat out | Reasoning | Tool calls | Reader in/out | Cost USD (est.) |",
              "|---|---|---|---|---|---|---|---|---|"]
    for d in sorted((V02 / "runs").iterdir()):
        if not d.is_dir() or d.name.startswith("PILOT"):
            continue
        sf = d / "run-summary.json"
        if not sf.exists():
            continue
        s = load_json(sf)
        if not s.get("completed"):
            continue
        c, r = s["chat_totals"], s["reader_totals"]
        lines.append(f"| {s['runId']} | {s['workspace']} | {s['condition']} | "
                     f"{c['input_tokens']} | {c['output_tokens']} | {c['reasoning_tokens']} | "
                     f"{c['tool_calls']} | {r['input']}/{r['output']} | {s.get('api_cost_usd_estimate', '-')} |")

    out = V02 / "report" / "RESULTS.md"
    out.parent.mkdir(exist_ok=True)
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("wrote", out)


if __name__ == "__main__":
    main()
