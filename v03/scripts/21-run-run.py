"""21-run-run.py (Experiment B v03, self-reader) - execute ONE complete execution end to end.

Dry-baseline design:
  1. locate the execution in config\\run-matrix.json
  2. ON only: fresh clone of the agent's empty KB home (master\\<W>) -> runs\\<RUN-ID>\\workspace
     OFF: no workspace at all - the model has nothing but the chat window
  3. generate the per-execution stack config from config\\experiment-stack.template.json
     (filesystemWorkspace=false in BOTH conditions - no file server ever)
  4. call scripts\\10-switch-condition.ps1 (stop, verify-empty, start, tool surface,
     verify-config) - refuses to continue unless it exits 0
  5. run the sessions in order via 20-run-session.py
       integrations: OFF -> none at all; ON -> the agent only
     a session exit 1 is an ENVIRONMENT INCIDENT: the execution stops immediately
     (plan Section 7 - fix, journal in ..\\incident-journal.md, rerun with --force)
  6. post-run: KB snapshot (ON), stop-chat.ps1 token summary, run-summary.json,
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

V03 = Path(__file__).resolve().parent.parent
SCRIPTS = V03 / "scripts"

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
                        str(V03 / "config" / "system-prompt-experiment-B.md").replace("\\", "\\\\"))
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


def prefill_run_log(run_dir, entry, phase, expected, verification, session_summaries, completed):
    lines = [f"# Run Log - {entry['runId']} (auto-prefilled {datetime.now():%Y-%m-%d %H:%M})", ""]
    lines += ["| Field | Value |", "|---|---|"]
    engine_commit = next((c["actual"] for c in verification.get("checks", [])
                          if str(c.get("check", "")).startswith("engine commit")), "?")
    lines += [f"| Execution ID | {entry['runId']} |",
              f"| Phase / condition | {phase} / {entry['condition']} |",
              f"| Scenario | {entry['workspace']} (dry baseline, pure chat) |",
              f"| Chat model / context / seed | {expected['chatModelKey']} / {expected['chatContextLength']} / {expected['chatSeed']} |",
              f"| Reader | self-reader: {expected['readerModel']} (the SAME LM Studio instance as the chat model; ON executions) |",
              f"| Engine commit at run time (recorded, not frozen) | {engine_commit} |",
              f"| Verification | passed={verification.get('passed')} ({len(verification.get('checks', []))} checks, see verification-report.json) |",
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
              "- [x] per-turn request/response JSONs archived",
              f"- [{'x' if entry['condition'] == 'ON' else ' '}] kb-snapshot.zip archived (ON executions)",
              "- [x] stop-chat token summary in logs\\",
              "- [ ] execution reviewed by the operator"]
    (Path(run_dir) / "RUN-LOG.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--run-id", required=True)
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--skip-switch", action="store_true",
                    help="reuse the already-running stack (pilot debugging ONLY)")
    args = ap.parse_args()

    matrix = load_json(V03 / "config" / "run-matrix.json")
    expected = run_session_mod.apply_researcher_env(load_json(V03 / "config" / "expected-env.json"))
    phase, entry = find_run(matrix, args.run_id)
    run_dir = V03 / "runs" / entry["runId"]
    summary_file = run_dir / "run-summary.json"
    if summary_file.exists() and not args.force:
        prior = load_json(summary_file)
        if prior.get("completed"):
            raise SystemExit(f"{entry['runId']} is already COMPLETE - use --force only for an incident rerun (plan Section 7).")
        print(f"{entry['runId']} has an INCOMPLETE prior attempt (incident) - redoing fresh.")

    if run_dir.exists() and args.force:
        subprocess.run(["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass",
                        "-File", str(SCRIPTS / "10-switch-condition.ps1"), "-StopOnly"])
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
            subprocess.run(["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass",
                            "-File", str(SCRIPTS / "10-switch-condition.ps1"), "-StopOnly"])
            for attempt in range(5):
                try:
                    shutil.rmtree(workspace, onexc=lambda f, p, e: (Path(p).chmod(0o777), f(p)))
                    break
                except OSError:
                    if attempt == 4:
                        raise
                    time.sleep(3)
        master = V03 / "master" / entry["workspace"]
        shutil.copytree(master, workspace)
        print(f"Agent KB home cloned (empty skeleton): {master} -> {workspace}")
    else:
        workspace = run_dir  # placeholder path only; all agents stay disabled in OFF
        print("OFF condition: no workspace, no tools - dry chat only.")

    # 3. per-execution stack config
    stats_log = run_dir / "logs"
    stack_cfg_path = run_dir / "stack-config.json"
    make_stack_config(V03 / "config" / "experiment-stack.template.json",
                      stack_cfg_path, entry["agent"], entry["condition"], workspace, stats_log)

    # 4. reconfigure + verify
    if not args.skip_switch:
        ps_args = ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass",
                   "-File", str(SCRIPTS / "10-switch-condition.ps1"),
                   "-RunDir", str(run_dir), "-Condition", entry["condition"],
                   "-StackConfig", str(stack_cfg_path), "-AgentName", entry["agent"]]
        print("Switching condition:", " ".join(ps_args[6:]))
        rc = subprocess.run(ps_args).returncode
        if rc != 0:
            raise SystemExit(f"10-switch-condition.ps1 FAILED (exit {rc}) - environment incident BEFORE test traffic: journal, fix, rerun.")
    verification = load_json(run_dir / "verification-report.json") if (run_dir / "verification-report.json").exists() \
        else {"passed": None, "checks": [], "note": "--skip-switch used"}

    # 5. sessions
    test_tasks = V03 / "test-tasks" / f"{entry['workspace']}.json"
    integrations = []
    if entry["condition"] == "ON":
        integrations = [f"mcp/{entry['agent']}"]
    session_summaries = []
    incident = False
    for session_id in entry["sessions"]:
        rc = run_session_mod.run_session(test_tasks, session_id, run_dir, integrations,
                                         V03 / "config" / "expected-env.json")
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
    subprocess.run(["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass",
                    "-File", str(Path(expected["engineRepo"]) / "scripts" / "stop-chat.ps1"),
                    "-StatsLog", str(stats_log)])

    completed = (not incident) and all(s["completed"] for s in session_summaries) and \
        len(session_summaries) == len(entry["sessions"])
    run_summary = {
        "runId": entry["runId"], "phase": phase, "workspace": entry["workspace"],
        "condition": entry["condition"],
        "completed": completed,
        "incident": incident,
        "startedAt": datetime.fromtimestamp(t0).strftime("%Y-%m-%dT%H:%M:%S"),
        "wall_seconds_total": round(time.time() - t0, 1),
        "sessions": {s["session"]: s["totals"] for s in session_summaries},
        "reader_totals": {
            "input": sum(s["reader_delta"]["input"] for s in session_summaries),
            "output": sum(s["reader_delta"]["output"] for s in session_summaries),
            "calls": sum(s["reader_delta"]["calls"] for s in session_summaries),
            "cached": sum(s["reader_delta"]["cached"] for s in session_summaries),
        },
        "chat_totals": {
            "input_tokens": sum(s["totals"]["input_tokens"] for s in session_summaries),
            "output_tokens": sum(s["totals"]["total_output_tokens"] for s in session_summaries),
            "reasoning_tokens": sum(s["totals"]["reasoning_output_tokens"] for s in session_summaries),
            "tool_calls": sum(s["totals"]["tool_calls"] for s in session_summaries),
        },
    }
    summary_file.write_text(json.dumps(run_summary, indent=2, ensure_ascii=False), encoding="utf-8")
    prefill_run_log(run_dir, entry, phase, expected, verification, session_summaries, completed)
    print(f"\nEXECUTION {'COMPLETE' if completed else 'STOPPED (incident)'}: {entry['runId']} "
          f"({run_summary['wall_seconds_total']} s). Archive: {run_dir}")
    sys.exit(0 if completed else 1)


if __name__ == "__main__":
    main()
