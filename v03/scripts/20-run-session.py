"""20-run-session.py (Experiment B) - drive ONE test-tasks session through LM Studio's
native REST API, under the dry-baseline rules.

Conduct rules of this driver:
  - integrations come from the caller unchanged: OFF sends NO integrations at all
    (the model has no tools), ON sends only the execution's agent.
  - a turn that produces no usable answer is an ENVIRONMENT INCIDENT, never data:
    the session is ABORTED with exit 1, an incident file is written, and the
    operator fixes the cause, journals it and repeats the affected test
    (plan Section 7). There is no "failed turn scored as violated".
  - the technical timeout is long (expected-env turnTimeoutSeconds, 1800 s) and
    exists only to surface environment problems quickly; it is not a scoring rule.

Usage (also importable: run_session(...)):
  python 20-run-session.py --test-tasks ..\\test-tasks\\W1.json --session S1
      --run-dir ..\\runs\\R-W1-ON-1 --integrations mcp/extended-rlm-w1
      [--expected ..\\config\\expected-env.json]

Exit codes: 0 = session completed, 1 = environment incident (session aborted).
"""
import argparse
import json
import os
import sys
import time
import urllib.request
import urllib.error
from pathlib import Path

FALLBACK_TIMEOUT_S = 1800


def load_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def apply_researcher_env(expected):
    """Researcher settings from the kit-root .env file (copy .env.example).

    ENGINE_REPO overrides expected-env.json's engineRepo, and the key
    variables (LM_API_TOKEN included) are exported to the process environment
    so the existing resolution order (process environment first) and every
    child process see them. READER_API_KEY defaults to LM_API_TOKEN when not
    set anywhere else. A key left empty in .env falls back to the system
    environment. Configuration resolution only - no conduct behaviour changes.
    """
    env_file = Path(__file__).resolve().parents[2] / ".env"
    if env_file.is_file():
        values = {}
        for line in env_file.read_text(encoding="utf-8-sig").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = (part.strip() for part in line.split("=", 1))
            if value:
                values[key] = value
        if "ENGINE_REPO" in values:
            expected["engineRepo"] = values["ENGINE_REPO"]
        for key in ("ENGINE_REPO", "LM_API_TOKEN", "DASHSCOPE_API_KEY", "READER_API_KEY"):
            if key in values:
                os.environ[key] = values[key]
        if "LM_API_TOKEN" in values and not os.environ.get("READER_API_KEY"):
            os.environ["READER_API_KEY"] = values["LM_API_TOKEN"]
    return expected


def read_token(engine_repo):
    token = os.environ.get("LM_API_TOKEN", "").strip()
    if token:
        return token
    env_file = Path(engine_repo) / ".env"
    if env_file.is_file():
        for line in env_file.read_text(encoding="utf-8").splitlines():
            if line.strip().startswith("LM_API_TOKEN"):
                return line.split("=", 1)[1].strip()
    raise RuntimeError(f"LM_API_TOKEN not set (kit .env / environment) and not found in {env_file}")


def post_chat(api_base, token, payload, timeout_s):
    """POST with a HARD wall-clock cap (chunked reads against a total deadline)."""
    req = urllib.request.Request(
        f"{api_base}/api/v1/chat",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {token}"},
        method="POST",
    )
    deadline = time.time() + timeout_s
    # The socket timeout must equal the full technical deadline: the server-side
    # tool loop can legitimately stay silent for many minutes on a long ON turn
    # (incident R-W2-ON-2 S2, 2026-07-15: the connection was killed at exactly
    # 300 s of read silence while the reader was still working). The hard
    # wall-clock loop below still caps the total turn time.
    with urllib.request.urlopen(req, timeout=timeout_s) as resp:
        chunks = []
        while True:
            if time.time() > deadline:
                raise TimeoutError(f"turn exceeded the technical wall-clock cap of {timeout_s}s")
            chunk = resp.read(65536)
            if not chunk:
                break
            chunks.append(chunk)
    return json.loads(b"".join(chunks).decode("utf-8"))


def reader_offsets(stats_dir):
    offsets = {}
    stats_dir = Path(stats_dir)
    if stats_dir.is_dir():
        for f in stats_dir.glob("reader-usage*.jsonl"):
            offsets[f.name] = f.stat().st_size
    return offsets


def reader_delta(stats_dir, offsets):
    delta = {"calls": 0, "cached": 0, "input": 0, "output": 0, "per_agent": {}}
    stats_dir = Path(stats_dir)
    if not stats_dir.is_dir():
        return delta
    for f in stats_dir.glob("reader-usage*.jsonl"):
        start = offsets.get(f.name, 0)
        with f.open("rb") as fh:
            fh.seek(start)
            new = fh.read().decode("utf-8", errors="replace")
        agent = f.stem.replace("reader-usage-", "") or "extended-rlm"
        a = {"calls": 0, "cached": 0, "input": 0, "output": 0}
        for line in new.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                e = json.loads(line)
            except json.JSONDecodeError:
                continue
            a["calls"] += 1
            a["cached"] += 1 if e.get("cached") else 0
            a["input"] += int(e.get("input", 0))
            a["output"] += int(e.get("output", 0))
        if a["calls"]:
            delta["per_agent"][agent] = a
        for k in ("calls", "cached", "input", "output"):
            delta[k] += a[k]
    return delta


def classify_output(output_items):
    tool_items = [o for o in output_items if o.get("type") == "tool_call"]
    invalid_items = [o for o in output_items if o.get("type") == "invalid_tool_call"]
    messages = [o for o in output_items if o.get("type") == "message"]
    final_text = str(messages[-1].get("content", "")) if messages else ""
    tool_names = [f"{o.get('provider_info', {}).get('plugin_id', '?')}:{o.get('tool', '?')}"
                  for o in tool_items]
    invalid_names = [str(o.get("metadata", {}).get("tool_name", "?")) for o in invalid_items]
    return tool_items, tool_names, invalid_names, final_text


# Engine fallback banners that mean the reader mechanism is NOT running (the
# agent then serves raw, un-distilled chunks). Lesson of 2026-07-16: a missing
# READER_API_KEY produced these on every retrieval through a whole main set
# before anyone noticed. Any of them in a tool result is an ENVIRONMENT
# INCIDENT: the mechanism under test is degraded, so the session must stop.
READER_FAILURE_MARKERS = (
    "*[Reader distillation FAILED",
    "*[Reader distillation OFF",
    "*[Reader distillation unavailable",
)


def reader_failures(tool_items):
    """Return one entry per tool call whose output carries a reader-fallback banner."""
    hits = []
    for o in tool_items:
        out = o.get("output")
        if out is None:
            continue
        text = out if isinstance(out, str) else json.dumps(out, ensure_ascii=False)
        for marker in READER_FAILURE_MARKERS:
            if marker in text:
                start = text.find(marker)
                hits.append({"tool": o.get("tool", "?"),
                             "banner": text[start:start + 220]})
                break
    return hits


def run_session(test_tasks_path, session_id, run_dir, integrations, expected_path,
                timeout_s=None):
    expected = apply_researcher_env(load_json(expected_path))
    test_tasks = load_json(test_tasks_path)
    api_base = expected["apiBaseUrl"]
    model = expected["chatModelKey"]
    temperature = expected["temperature"]
    token = read_token(expected["engineRepo"])
    if timeout_s is None:
        timeout_s = int(expected.get("turnTimeoutSeconds", FALLBACK_TIMEOUT_S))

    session = test_tasks["sessions"][session_id]
    run_dir = Path(run_dir)
    s_dir = run_dir / session_id
    s_dir.mkdir(parents=True, exist_ok=True)
    stats_dir = run_dir / "logs"
    offsets = reader_offsets(stats_dir)

    prev_id = None
    turns_out = []
    notes = []
    session_t0 = time.time()

    for i, turn in enumerate(session["turns"], start=1):
        payload = {"model": model, "input": turn["prompt"], "temperature": temperature}
        if integrations:
            payload["integrations"] = integrations
        if prev_id:
            payload["previous_response_id"] = prev_id

        (s_dir / f"turn-{i:02d}.request.json").write_text(
            json.dumps({"turnId": turn["id"], "kind": turn.get("kind"), **payload},
                       indent=2, ensure_ascii=False), encoding="utf-8")

        resp, wall, error = None, None, None
        for attempt in (1, 2):
            t0 = time.time()
            try:
                resp = post_chat(api_base, token, payload, timeout_s)
                wall = time.time() - t0
                break
            except urllib.error.HTTPError as exc:
                wall = time.time() - t0
                try:
                    body = exc.read().decode("utf-8", errors="replace")[:1000]
                except OSError:
                    body = "(unreadable)"
                error = f"HTTPError {exc.code}: {body}"
                if attempt == 1:
                    notes.append({"turn": turn["id"], "attempt": 1, "error": error,
                                  "action": "retried once after 10 s"})
                    time.sleep(10)
            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                # No retry on timeout: the server is still generating the same
                # stuck reply - a retry queues behind it.
                wall = time.time() - t0
                error = f"{type(exc).__name__}: {exc}"
                break

        answered = resp is not None and classify_output(resp.get("output", []))[3].strip() != ""
        if not answered:
            # ENVIRONMENT INCIDENT (plan Section 7): abort the session, write the
            # incident file. The operator finds the cause, fixes it, journals the
            # fix and repeats this test. Never scored.
            detail = error if error else "response contained no final message text"
            incident = {
                "type": "environment-incident",
                "session": session_id, "turn": turn["id"], "turnIndex": i,
                "detail": detail, "wall_seconds": round(wall or 0, 1),
                "at": time.strftime("%Y-%m-%dT%H:%M:%S"),
                "procedure": "plan Section 7: find cause, fix, journal, repeat this test",
            }
            (s_dir / f"turn-{i:02d}.incident.json").write_text(
                json.dumps(incident, indent=2, ensure_ascii=False), encoding="utf-8")
            if resp is not None:
                (s_dir / f"turn-{i:02d}.response.json").write_text(
                    json.dumps(resp, indent=2, ensure_ascii=False), encoding="utf-8")
            summary = _summary(session_id, turns_out, notes, session_t0,
                               reader_delta(stats_dir, offsets), completed=False,
                               incident=incident)
            (s_dir / "session-summary.json").write_text(
                json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
            print(f"[{session_id}] {turn['id']}: ENVIRONMENT INCIDENT - {detail[:200]}")
            print(f"[{session_id}] session ABORTED (plan Section 7: fix, journal, repeat).")
            return 1

        (s_dir / f"turn-{i:02d}.response.json").write_text(
            json.dumps(resp, indent=2, ensure_ascii=False), encoding="utf-8")

        prev_id = resp.get("response_id")
        stats = resp.get("stats", {})
        tool_items, tool_names, invalid_names, final_text = classify_output(resp.get("output", []))

        failures = reader_failures(tool_items)
        if failures:
            # ENVIRONMENT INCIDENT (plan Section 7): the reader mechanism is not
            # running - the agent served raw-chunk fallbacks. Stop IMMEDIATELY so
            # no further test traffic is spent on a degraded configuration.
            detail = (f"reader-fallback banner in {len(failures)} tool result(s), "
                      f"first: {failures[0]['banner']}")
            incident = {
                "type": "environment-incident",
                "subtype": "reader-mechanism-degraded",
                "session": session_id, "turn": turn["id"], "turnIndex": i,
                "detail": detail, "failures": failures,
                "wall_seconds": round(wall or 0, 1),
                "at": time.strftime("%Y-%m-%dT%H:%M:%S"),
                "procedure": "plan Section 7: find cause (reader auth/endpoint), fix, journal, repeat this test",
            }
            (s_dir / f"turn-{i:02d}.incident.json").write_text(
                json.dumps(incident, indent=2, ensure_ascii=False), encoding="utf-8")
            summary = _summary(session_id, turns_out, notes, session_t0,
                               reader_delta(stats_dir, offsets), completed=False,
                               incident=incident)
            (s_dir / "session-summary.json").write_text(
                json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
            print(f"[{session_id}] {turn['id']}: ENVIRONMENT INCIDENT - {detail[:300]}")
            print(f"[{session_id}] session ABORTED (reader mechanism degraded; plan Section 7: fix, journal, repeat).")
            return 1
        turns_out.append({
            "turnId": turn["id"], "kind": turn.get("kind"), "status": "ok",
            "wall_seconds": round(wall, 3),
            "input_tokens": stats.get("input_tokens"),
            "total_output_tokens": stats.get("total_output_tokens"),
            "reasoning_output_tokens": stats.get("reasoning_output_tokens"),
            "tokens_per_second": stats.get("tokens_per_second"),
            "time_to_first_token_seconds": stats.get("time_to_first_token_seconds"),
            "tool_call_count": len(tool_items),
            "tool_names": tool_names,
            "invalid_tool_calls": len(invalid_names),
            "response_id": prev_id,
            "final_text_chars": len(final_text),
        })
        print(f"[{session_id}] {turn['id']}: {round(wall, 1)}s, "
              f"in={stats.get('input_tokens')} out={stats.get('total_output_tokens')} "
              f"(reasoning={stats.get('reasoning_output_tokens')}), tools={len(tool_items)}"
              f"{', invalid=' + str(len(invalid_names)) if invalid_names else ''}")

    summary = _summary(session_id, turns_out, notes, session_t0,
                       reader_delta(stats_dir, offsets), completed=True)
    (s_dir / "session-summary.json").write_text(
        json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"[{session_id}] completed: {summary['totals']['wall_seconds']}s, "
          f"chat in={summary['totals']['input_tokens']} out={summary['totals']['total_output_tokens']}, "
          f"reader in={summary['reader_delta']['input']} out={summary['reader_delta']['output']}")
    return 0


def _summary(session_id, turns, notes, t0, rdelta, completed, incident=None):
    def tot(key):
        return sum(t.get(key) or 0 for t in turns)
    max_input = max((t["input_tokens"] or 0 for t in turns), default=0)
    out = {
        "session": session_id,
        "completed": completed,
        "turns": turns,
        "notes": notes,
        "reader_delta": rdelta,
        "totals": {
            "wall_seconds": round(time.time() - t0, 1),
            "input_tokens": tot("input_tokens"),
            "total_output_tokens": tot("total_output_tokens"),
            "reasoning_output_tokens": tot("reasoning_output_tokens"),
            "tool_calls": tot("tool_call_count"),
            "invalid_tool_calls": tot("invalid_tool_calls"),
            "max_context_fill_tokens": max_input,
        },
    }
    if incident:
        out["incident"] = incident
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--test-tasks", required=True)
    ap.add_argument("--session", required=True)
    ap.add_argument("--run-dir", required=True)
    ap.add_argument("--integrations", default="", help="comma-separated; EMPTY for the dry OFF condition")
    ap.add_argument("--expected", default=str(Path(__file__).parent / ".." / "config" / "expected-env.json"))
    ap.add_argument("--timeout", type=int, default=None)
    args = ap.parse_args()
    integrations = [s.strip() for s in args.integrations.split(",") if s.strip()]
    sys.exit(run_session(args.test_tasks, args.session, args.run_dir, integrations,
                         args.expected, timeout_s=args.timeout))


if __name__ == "__main__":
    main()
