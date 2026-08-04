"""21-run-run.py (Experiment B v02) - execute ONE complete execution end to end.

Dry-baseline design, large API engine:
  1. locate the execution in config\\run-matrix.json
  2. ON only: fresh clone of the agent's empty KB home (master\\<W>) -> runs\\<RUN-ID>\\workspace
     OFF: no workspace at all - the model has nothing but the chat window
  3. generate the per-execution stack config from config\\experiment-stack.template.json
     (filesystemWorkspace=false in BOTH conditions - no file server ever)
  4. call scripts\\12-verify-execution.py (key, endpoint, statelessness evidence,
     tool surface, empty KB, engine commit recorded) - refuses to continue
     unless it exits 0
  5. run the sessions in order via 20-run-session.py
       integrations: OFF -> none at all; ON -> the agent only
     a session exit 1 is an ENVIRONMENT INCIDENT: the execution stops immediately
     (plan Section 7 - fix, journal in ..\\incident-journal.md, rerun with --force)
  6. post-run: KB snapshot (ON), run-summary.json with the API cost estimate,
     prefilled RUN-LOG.md

Usage:
  python 21-run-run.py --run-id R-W1-ON-1
  python 21-run-run.py --run-id R-W1-ON-1 --force     (rerun after an incident fix)
"""
import argparse
import importlib.util
import json
import shutil
import subprocess
import sys
import time
import zipfile
from datetime import datetime
from pathlib import Path

V02 = Path(__file__).resolve().parent.parent
SCRIPTS = V02 / "scripts"

_spec = importlib.util.spec_from_file_location("run_session_mod", SCRIPTS / "20-run-session.py")
run_session_mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(run_session_mod)


def load_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def find_run(matrix, run_id):
    for phase in ("pilot", "main"):
        for entry in matrix.get(phase, []):
            if entry["runId"] == run_id:
                return phase, entry
    raise SystemExit(f"Execution '{run_id}' not found in run-matrix.json")


def make_stack_config(template_path, out_path, agent_name, condition, workspace, stats_log):
    text = Path(template_path).read_text(encoding="utf-8-sig")
    text = text.replace("{{WORKSPACE}}", str(workspace).replace("\\", "\\\\"))
    text = text.replace("{{STATS_LOG}}", str(stats_log).replace("\\", "\\\\"))
    text = text.replace("{{SYSTEM_PROMPT}}",
                        str(V02 / "config" / "system-prompt-experiment-B.md").replace("\\", "\\\\"))
    cfg = json.loads(text)
    for agent in cfg["agents"]:
        agent["enabled"] = (condition == "ON" and agent["name"] == agent_name)
    Path(out_path).write_text(json.dumps(cfg, indent=2, ensure_ascii=False), encoding="utf-8")
    return cfg


def snapshot_kb(workspace, out_zip):
    workspace = Path(workspace)
    targets = ["RULES.md", "AGENT.md"]
    with zipfile.ZipFile(out_zip, "w", zipfile.ZIP_DEFLATED) as z:
        for name in targets:
            f = workspace / name
            if f.is_file():
                z.write(f, name)
        kb = workspace / ".kb"
        if kb.is_dir():
            for f in kb.rglob("*"):
                if f.is_file():
                    z.write(f, str(f.relative_to(workspace)))


def cost_estimate(chat_in, chat_out, reader_in, reader_out, expected):
    prices = expected.get("pricesPerMillionUsd", {})
    chat_p = prices.get(expected["chatModelKey"], {"in": 0, "out": 0})
    reader_p = prices.get(expected["readerModel"], {"in": 0, "out": 0})
    usd = (chat_in * chat_p["in"] + chat_out * chat_p["out"]
           + reader_in * reader_p["in"] + reader_out * reader_p["out"]) / 1_000_000
    return round(usd, 4)


def prefill_run_log(run_dir, entry, phase, expected, verification, session_summaries, completed, cost_usd):
    lines = [f"# Run Log - {entry['runId']} (auto-prefilled {datetime.now():%Y-%m-%d %H:%M})", ""]
    lines += ["| Field | Value |", "|---|---|"]
    engine_commit = next((c["actual"] for c in verification.get("checks", [])
                          if str(c.get("check", "")).startswith("engine commit")), "?")
    lines += [f"| Execution ID | {entry['runId']} |",
              f"| Phase / condition | {phase} / {entry['condition']} |",
              f"| Scenario | {entry['workspace']} (dry baseline, pure chat) |",
              f"| Chat model / provider / seed | {expected['chatModelKey']} / {expected['chatProvider']} / {expected['chatSeed']} |",
              f"| Reader | {expected['readerModel']} @ {expected['readerProvider']} (ON executions) |",
              f"| Engine commit at run time (recorded, not frozen) | {engine_commit} |",
              f"| Verification | passed={verification.get('passed')} ({len(verification.get('checks', []))} checks, see verification-report.json) |",
              f"| API cost estimate (USD) | {cost_usd} |",
              f"| Completed | {completed} |",
              ""]
    lines += ["## Sessions", "",
              "| Session | Completed | Wall s | Chat in/out tokens | Reasoning tokens | Tool calls | Reader in/out (calls, cached) | Max ctx fill tokens |",
              "|---|---|---|---|---|---|---|---|"]
    for s in session_summaries:
        t, r = s["totals"], s["reader_delta"]
        lines.append(f"| {s['session']} | {s['completed']} | {t['wall_seconds']} | "
                     f"{t['input_tokens']}/{t['total_output_tokens']} | {t['reasoning_output_tokens']} | "
                     f"{t['tool_calls']} | {r['input']}/{r['output']} ({r['calls']}, {r['cached']}) | "
                     f"{t['max_context_fill_tokens']} |")
    lines += ["", "## Notes and incidents", ""]
    for s in session_summaries:
        for d in s.get("notes", []):
            lines.append(f"- {s['session']} {d}")
        if s.get("incident"):
            lines.append(f"- {s['session']} ENVIRONMENT INCIDENT: {s['incident']['detail']} "
                         f"(plan Section 7 - fix, journal, rerun with --force)")
    lines += ["- (operator adds observations here)", "",
              "## Post-run checklist", "",
              "- [x] verification-report.json archived",
              "- [x] per-turn request/response/rounds JSONs archived",
              f"- [{'x' if entry['condition'] == 'ON' else ' '}] kb-snapshot.zip archived (ON executions)",
              "- [ ] execution reviewed by the operator"]
    (Path(run_dir) / "RUN-LOG.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--run-id", required=True)
    ap.add_argument("--force", action="store_true")
    args = ap.parse_args()

    matrix = load_json(V02 / "config" / "run-matrix.json")
    expected = run_session_mod.apply_researcher_env(load_json(V02 / "config" / "expected-env.json"))
    phase, entry = find_run(matrix, args.run_id)
    run_dir = V02 / "runs" / entry["runId"]
    summary_file = run_dir / "run-summary.json"
    if summary_file.exists() and not args.force:
        prior = load_json(summary_file)
        if prior.get("completed"):
            raise SystemExit(f"{entry['runId']} is already COMPLETE - use --force only for an incident rerun (plan Section 7).")
        print(f"{entry['runId']} has an INCOMPLETE prior attempt (incident) - redoing fresh.")

    if run_dir.exists() and args.force:
        for attempt in range(5):
            try:
                shutil.rmtree(run_dir, onexc=lambda f, p, e: (Path(p).chmod(0o777), f(p)))
                break
            except OSError:
                if attempt == 4:
                    raise
                time.sleep(3)
    run_dir.mkdir(parents=True, exist_ok=True)
    t0 = time.time()

    # 2. workspace: ON -> fresh clone of the agent's empty KB home; OFF -> none.
    workspace = run_dir / "workspace"
    if entry["condition"] == "ON":
        if workspace.exists():
            shutil.rmtree(workspace, onexc=lambda f, p, e: (Path(p).chmod(0o777), f(p)))
        master = V02 / "master" / entry["workspace"]
        shutil.copytree(master, workspace)
        print(f"Agent KB home cloned (empty skeleton): {master} -> {workspace}")
    else:
        workspace = run_dir  # placeholder path only; all agents stay disabled in OFF
        print("OFF condition: no workspace, no tools - dry chat only.")

    # 3. per-execution stack config
    stats_log = run_dir / "logs"
    stack_cfg_path = run_dir / "stack-config.json"
    make_stack_config(V02 / "config" / "experiment-stack.template.json",
                      stack_cfg_path, entry["agent"], entry["condition"], workspace, stats_log)

    # 4. verify BEFORE test traffic (internal building block 12)
    rc = subprocess.run([sys.executable, str(SCRIPTS / "12-verify-execution.py"),
                         "--run-dir", str(run_dir), "--condition", entry["condition"],
                         "--stack-config", str(stack_cfg_path),
                         "--agent-name", entry["agent"]]).returncode
    if rc != 0:
        raise SystemExit(f"12-verify-execution.py FAILED (exit {rc}) - environment incident BEFORE test traffic: journal, fix, rerun.")
    verification = load_json(run_dir / "verification-report.json")

    # 5. sessions
    test_tasks = V02 / "test-tasks" / f"{entry['workspace']}.json"
    integrations = []
    if entry["condition"] == "ON":
        integrations = [f"mcp/{entry['agent']}"]
    session_summaries = []
    incident = False
    for session_id in entry["sessions"]:
        rc = run_session_mod.run_session(test_tasks, session_id, run_dir, integrations,
                                         V02 / "config" / "expected-env.json", stack_cfg_path)
        s_summary = load_json(run_dir / session_id / "session-summary.json")
        session_summaries.append(s_summary)
        if rc != 0:
            incident = True
            print(f"ENVIRONMENT INCIDENT in {session_id} - execution stopped (plan Section 7).", file=sys.stderr)
            break
        time.sleep(3)

    # 6. post-run
    if entry["condition"] == "ON" and (run_dir / "workspace").exists():
        snapshot_kb(run_dir / "workspace", run_dir / "kb-snapshot.zip")
        print("KB snapshot written.")

    completed = (not incident) and all(s["completed"] for s in session_summaries) and \
        len(session_summaries) == len(entry["sessions"])
    chat_in = sum(s["totals"]["input_tokens"] for s in session_summaries)
    chat_out = sum(s["totals"]["total_output_tokens"] for s in session_summaries)
    reader_in = sum(s["reader_delta"]["input"] for s in session_summaries)
    reader_out = sum(s["reader_delta"]["output"] for s in session_summaries)
    cost_usd = cost_estimate(chat_in, chat_out, reader_in, reader_out, expected)
    run_summary = {
        "runId": entry["runId"], "phase": phase, "workspace": entry["workspace"],
        "condition": entry["condition"],
        "completed": completed,
        "incident": incident,
        "startedAt": datetime.fromtimestamp(t0).strftime("%Y-%m-%dT%H:%M:%S"),
        "wall_seconds_total": round(time.time() - t0, 1),
        "sessions": {s["session"]: s["totals"] for s in session_summaries},
        "reader_totals": {
            "input": reader_in, "output": reader_out,
            "calls": sum(s["reader_delta"]["calls"] for s in session_summaries),
            "cached": sum(s["reader_delta"]["cached"] for s in session_summaries),
        },
        "chat_totals": {
            "input_tokens": chat_in,
            "output_tokens": chat_out,
            "reasoning_tokens": sum(s["totals"]["reasoning_output_tokens"] for s in session_summaries),
            "tool_calls": sum(s["totals"]["tool_calls"] for s in session_summaries),
        },
        "api_cost_usd_estimate": cost_usd,
    }
    summary_file.write_text(json.dumps(run_summary, indent=2, ensure_ascii=False), encoding="utf-8")
    prefill_run_log(run_dir, entry, phase, expected, verification, session_summaries, completed, cost_usd)
    print(f"\nEXECUTION {'COMPLETE' if completed else 'STOPPED (incident)'}: {entry['runId']} "
          f"({run_summary['wall_seconds_total']} s, ~${cost_usd}). Archive: {run_dir}")
    sys.exit(0 if completed else 1)


if __name__ == "__main__":
    main()
