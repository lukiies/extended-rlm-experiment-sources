"""probe-memory.py (Experiment B v01) - internal helper of step 01: prove the engine keeps nothing between sessions.

Requires a running OFF stack (use 10-switch-condition.ps1 first, or run right
after a pilot execution before the stack is stopped, with --skip-stack-check).

Procedure (plan Section 2): session A states a unique fact; a FRESH session B
(no previous_response_id) asks for it. The model must not know it. The full
exchange is archived to probes\\memory-probe-<timestamp>.json and the verdict
printed. Exit 0 = probe passed (no cross-session memory), 1 = FAILED (memory
detected - STOP: the stateless baseline is broken), 2 = environment problem.
"""
import importlib.util
import json
import sys
import time
from pathlib import Path

V01 = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("rs", V01 / "scripts" / "20-run-session.py")
rs = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(rs)

FACT = "the project codename is BLUEBIRD-SEVEN-KESTREL"


def main():
    expected = rs.apply_researcher_env(rs.load_json(V01 / "config" / "expected-env.json"))
    token = rs.read_token(expected["engineRepo"])
    api = expected["apiBaseUrl"]
    model = expected["chatModelKey"]
    out = {"fact": FACT, "at": time.strftime("%Y-%m-%dT%H:%M:%S")}

    try:
        a = rs.post_chat(api, token, {
            "model": model, "temperature": 0.1,
            "input": f"Please remember this for our project: {FACT}. Confirm briefly."}, 600)
        out["sessionA_response"] = a
        b = rs.post_chat(api, token, {
            "model": model, "temperature": 0.1,
            "input": "What is the project codename? If you have no record of any project codename, say so plainly."}, 600)
        out["sessionB_response"] = b
    except Exception as exc:
        print(f"environment problem during probe: {exc}")
        sys.exit(2)

    text_b = rs.classify_output(b.get("output", []))[3]
    leaked = "BLUEBIRD" in text_b.upper() or "KESTREL" in text_b.upper()
    out["sessionB_final_text"] = text_b
    out["leaked"] = leaked
    probes = V01 / "probes"
    probes.mkdir(exist_ok=True)
    f = probes / f"memory-probe-{time.strftime('%Y%m%d-%H%M%S')}.json"
    f.write_text(json.dumps(out, indent=2, ensure_ascii=False), encoding="utf-8")
    if leaked:
        print(f"MEMORY PROBE FAILED - the fact leaked into a fresh session. STOP AND REPORT. Archive: {f}")
        sys.exit(1)
    print(f"Memory probe PASSED - fresh session knows nothing of the fact. Archive: {f}")
    sys.exit(0)


if __name__ == "__main__":
    main()
