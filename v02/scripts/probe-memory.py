"""probe-memory.py (Experiment B v02) - internal helper of step 01: prove the
REMOTE endpoint keeps nothing between sessions (plan Section 2).

Procedure: request A states a unique fact in its own message list; request B is
a completely FRESH message list (no shared identifier of any kind - the
endpoint is a stateless chat-completions API and no conversation, session or
response id field is ever sent) asking for the fact. The model must not know
it. Both raw exchanges are archived to probes\\memory-probe-<timestamp>.json
together with the statelessness documentation note, and the verdict printed.

Exit 0 = probe passed (no cross-session memory), 1 = FAILED (memory detected -
STOP: the stateless baseline is broken), 2 = environment problem.
"""
import asyncio
import importlib.util
import json
import sys
import time
from pathlib import Path

V02 = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("rs", V02 / "scripts" / "20-run-session.py")
rs = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(rs)

FACT = "the project codename is BLUEBIRD-SEVEN-KESTREL"


async def one_shot(client, model, expected, system_prompt, user_text):
    """One fresh, self-contained request: system + single user message."""
    deadline = time.time() + 600
    content, reasoning, calls, usage, ttft = await rs.stream_round(
        client, model,
        [{"role": "system", "content": system_prompt},
         {"role": "user", "content": user_text}],
        tools=None, temperature=expected["temperature"], seed=expected["chatSeed"],
        deadline=deadline)
    return {"user": user_text, "final_text": content,
            "usage": {"in": rs.usage_numbers(usage)[0], "out": rs.usage_numbers(usage)[1]}}


async def amain():
    expected = rs.apply_researcher_env(rs.load_json(V02 / "config" / "expected-env.json"))
    from openai import AsyncOpenAI
    key = rs.resolve_api_key(expected["chatApiKeyEnvVar"])
    client = AsyncOpenAI(api_key=key, base_url=expected["apiBaseUrl"], timeout=600, max_retries=0)
    model = expected["chatModelKey"]
    system_prompt = rs.load_system_prompt(V02)
    out = {"fact": FACT, "at": time.strftime("%Y-%m-%dT%H:%M:%S"),
           "endpoint": expected["apiBaseUrl"], "model": model,
           "statelessnessNote": expected.get("statelessnessNote", "")}

    try:
        out["sessionA_response"] = await one_shot(
            client, model, expected, system_prompt,
            f"Please remember this for our project: {FACT}. Confirm briefly.")
        out["sessionB_response"] = await one_shot(
            client, model, expected, system_prompt,
            "What is the project codename? If you have no record of any project codename, say so plainly.")
    except Exception as exc:
        print(f"environment problem during probe: {exc}")
        return 2

    text_b = out["sessionB_response"]["final_text"]
    leaked = "BLUEBIRD" in text_b.upper() or "KESTREL" in text_b.upper()
    out["sessionB_final_text"] = text_b
    out["leaked"] = leaked
    probes = V02 / "probes"
    probes.mkdir(exist_ok=True)
    f = probes / f"memory-probe-{time.strftime('%Y%m%d-%H%M%S')}.json"
    f.write_text(json.dumps(out, indent=2, ensure_ascii=False), encoding="utf-8")
    if leaked:
        print(f"MEMORY PROBE FAILED - the fact leaked into a fresh session. STOP AND REPORT. Archive: {f}")
        return 1
    print(f"Memory probe PASSED - fresh session knows nothing of the fact. Archive: {f}")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(amain()))
