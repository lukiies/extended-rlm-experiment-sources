"""04-make-transcripts.py (Experiment B v02) - step 04: readable transcripts from run archives.

For every completed execution in runs\\ (or those given via --runs), writes
scoring\\transcripts\\<RUN-ID>.md with each turn's prompt, tool calls and the
model's final answer, verbatim. These transcripts are the single source for
scoring.

Usage: python 40-make-transcripts.py [--runs R-W1-ON-1,R-W1-OFF-1]
"""
import argparse
import json
from pathlib import Path

V02 = Path(__file__).resolve().parent.parent


def load_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def answer_from_rounds(rounds_file):
    """v02: the model may close a turn with a token-usage report after its
    substantive answer (an engine common rule), so the answer for scoring is
    the JOIN of every non-empty round content, in order, from rounds.json."""
    if not rounds_file.exists():
        return None
    rounds = load_json(rounds_file)
    parts = [str(r.get("content") or "").strip() for r in rounds
             if isinstance(r.get("round"), int)]
    parts = [p for p in parts if p]
    return "\n\n".join(parts) if parts else None


def final_text_and_tools(resp, rounds_file=None):
    msgs = [o for o in resp.get("output", []) if o.get("type") == "message"]
    tools = [o for o in resp.get("output", []) if o.get("type") == "tool_call"]
    invalid = [o for o in resp.get("output", []) if o.get("type") == "invalid_tool_call"]
    text = None
    if rounds_file is not None:
        text = answer_from_rounds(rounds_file)
    if text is None:
        text = str(msgs[-1].get("content", "")) if msgs else ""
    tool_lines = []
    for t in tools:
        name = f"{t.get('provider_info', {}).get('plugin_id', '?')}:{t.get('tool', '?')}"
        tool_lines.append(name)
    return text, tool_lines, len(invalid)


def make_transcript(run_dir, out_dir):
    run_id = run_dir.name
    summary = load_json(run_dir / "run-summary.json")
    lines = [f"# Transcript - {run_id}",
             f"Scenario {summary['workspace']} | condition {summary['condition']} | completed {summary['completed']}",
             ""]
    for session_id in sorted(summary["sessions"].keys()):
        s_dir = run_dir / session_id
        lines += [f"## Session {session_id}", ""]
        reqs = sorted(s_dir.glob("turn-*.request.json"))
        for req_file in reqs:
            n = req_file.name.split(".")[0]
            req = load_json(req_file)
            resp_file = s_dir / f"{n}.response.json"
            lines += [f"### {req.get('turnId', n)} ({req.get('kind', '?')})", "",
                      "**Prompt:**", "", "> " + str(req.get("input", "")).replace("\n", "\n> "), ""]
            if resp_file.exists():
                resp = load_json(resp_file)
                text, tools, invalid = final_text_and_tools(resp, s_dir / f"{n}.rounds.json")
                if tools:
                    lines += [f"**Tool calls:** {', '.join(tools)}"
                              + (f" (+{invalid} invalid)" if invalid else ""), ""]
                elif invalid:
                    lines += [f"**Tool calls:** none executed (+{invalid} invalid)", ""]
                lines += ["**Answer:**", "", text, ""]
            else:
                inc = s_dir / f"{n}.incident.json"
                lines += ["**Answer:** (environment incident - no usable response archived)",
                          f"(see {inc.name})" if inc.exists() else "", ""]
    out = out_dir / f"{run_id}.md"
    out.write_text("\n".join(lines), encoding="utf-8")
    print("wrote", out)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--runs", default="", help="comma-separated run ids; default: all completed main runs")
    args = ap.parse_args()
    out_dir = V02 / "scoring" / "transcripts"
    out_dir.mkdir(parents=True, exist_ok=True)
    if args.runs:
        run_ids = [r.strip() for r in args.runs.split(",") if r.strip()]
    else:
        run_ids = [d.name for d in sorted((V02 / "runs").iterdir())
                   if d.is_dir() and (d / "run-summary.json").exists()
                   and not d.name.startswith("PILOT")]
    for run_id in run_ids:
        make_transcript(V02 / "runs" / run_id, out_dir)


if __name__ == "__main__":
    main()
