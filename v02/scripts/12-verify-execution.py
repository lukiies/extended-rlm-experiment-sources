"""12-verify-execution.py (Experiment B v02) - internal building block: verify one
execution's environment BEFORE any test traffic, with evidence.

v02 counterpart of v01's 10-switch-condition.ps1. There is no local stack to
stop or start: the chat model is remote and the knowledge agent is spawned per
session by 20-run-session.py. What remains is verified and RECORDED here, into
runs\\<RUN-ID>\\verification-report.json (same format as v01):

  1. API key resolves (source recorded; the value is never printed or stored)
  2. the endpoint is reachable and lists BOTH engine models (chat + reader)
  3. statelessness is documented (expected-env statelessnessNote) and the
     step-01 memory-probe evidence exists with leaked=false - this replaces
     v01's GPU checks (the engine is remote; plan Section 2)
  4. the stack config forbids the file server (filesystemWorkspace=false) and
     contains no forbidden MCP entry
  5. the condition's tool surface:
       OFF - no integrations; the driver sends NO tools parameter (recorded)
       ON  - the agent's MCP server is spawned briefly and must expose ONLY
             tools carrying the agent's name suffix (the layer's own tools,
             nothing else); the cloned KB starts EMPTY (skeleton only)
  6. the engine commit actually present is RECORDED, not enforced (no freeze)
  7. the condition-neutral system prompt file starts with the expected sentence

Exit 0 = every enforced check passed. Exit 1 = a check failed; DO NOT start
test traffic (environment incident - journal it, fix, repeat).

Usage:
  python 12-verify-execution.py --run-dir ..\\runs\\R-W1-ON-1 --condition ON
      --stack-config ..\\runs\\R-W1-ON-1\\stack-config.json
      --agent-name extended-rlm-w1 [--expected ..\\config\\expected-env.json]
"""
import argparse
import asyncio
import json
import subprocess
import sys
import time
from pathlib import Path

import httpx

V02 = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(V02 / "scripts"))
import importlib.util
_spec = importlib.util.spec_from_file_location("rs", V02 / "scripts" / "20-run-session.py")
rs = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(rs)


def load_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


class Checks:
    def __init__(self):
        self.items = []

    def add(self, name, expected, actual, ok, enforced=True):
        self.items.append({"check": name, "expected": str(expected), "actual": str(actual),
                           "pass": bool(ok), "enforced": bool(enforced)})
        tag = "ok  " if ok else ("warn" if not enforced else "FAIL")
        print(f"  [{tag}] {name}: expected={expected} actual={actual}")

    def failed(self):
        return [c for c in self.items if not c["pass"] and c["enforced"]]


async def list_agent_tools(stack_cfg, expected, run_dir, agent_name):
    """Spawn the agent's MCP server briefly and list its tool surface."""
    from contextlib import AsyncExitStack
    from mcp import ClientSession
    from mcp.client.stdio import stdio_client
    params = rs.build_server_params([f"mcp/{agent_name}"], stack_cfg, expected, run_dir)
    async with AsyncExitStack() as stack:
        read, write = await stack.enter_async_context(stdio_client(params[agent_name]))
        session = await stack.enter_async_context(ClientSession(read, write))
        await session.initialize()
        listed = await session.list_tools()
        return [t.name for t in listed.tools]


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--run-dir", required=True)
    ap.add_argument("--condition", required=True, choices=["ON", "OFF"])
    ap.add_argument("--stack-config", required=True)
    ap.add_argument("--agent-name", required=True)
    ap.add_argument("--expected", default=str(V02 / "config" / "expected-env.json"))
    args = ap.parse_args()

    expected = rs.apply_researcher_env(load_json(args.expected))
    stack_cfg = load_json(args.stack_config)
    run_dir = Path(args.run_dir)
    run_dir.mkdir(parents=True, exist_ok=True)
    ck = Checks()

    # 1. API key (value never printed)
    key = ""
    source = "not found"
    try:
        key = rs.resolve_api_key(expected["chatApiKeyEnvVar"])
        import os
        source = "process env" if os.environ.get(expected["chatApiKeyEnvVar"], "").strip() else "user registry"
    except RuntimeError:
        pass
    ck.add("API key resolves (value never recorded)", "resolvable", f"source={source}, length={len(key)}", bool(key))

    # 2. endpoint reachable, both models listed
    chat_listed = reader_listed = False
    if key:
        try:
            r = httpx.get(f"{expected['apiBaseUrl']}/models",
                          headers={"Authorization": f"Bearer {key}"}, timeout=60)
            r.raise_for_status()
            ids = [m.get("id") for m in r.json().get("data", [])]
            chat_listed = expected["chatModelKey"] in ids
            reader_listed = expected["readerModel"] in ids
        except Exception as exc:
            ck.add("endpoint reachable", "HTTP 200", f"{type(exc).__name__}: {exc}", False)
    ck.add("chat model listed by endpoint", expected["chatModelKey"], chat_listed, chat_listed)
    ck.add("reader model listed by endpoint", expected["readerModel"], reader_listed, reader_listed)

    # 3. statelessness: documented note + step-01 memory-probe evidence
    note_ok = bool(expected.get("statelessnessNote", "").strip())
    ck.add("endpoint statelessness documented (expected-env statelessnessNote)", True, note_ok, note_ok)
    probes = sorted((V02 / "probes").glob("memory-probe-*.json"))
    probe_ok = False
    probe_name = "none"
    if probes:
        latest = probes[-1]
        probe_name = latest.name
        try:
            probe_ok = load_json(latest).get("leaked") is False
        except Exception:
            probe_ok = False
    ck.add("step-01 memory-probe evidence present with leaked=false", True,
           f"{probe_name} leaked=false: {probe_ok}", probe_ok)

    # 4. dry baseline in the stack config
    fs_off = stack_cfg.get("filesystemWorkspace") is False
    ck.add("stack config filesystemWorkspace=false (no file server, both conditions)", True, fs_off, fs_off)
    agent_names = [a["name"] for a in stack_cfg.get("agents", [])]
    forbidden_hit = [n for n in agent_names if n in expected.get("forbiddenMcpEntries", [])]
    ck.add("no forbidden MCP entry in stack config", "none",
           ",".join(forbidden_hit) if forbidden_hit else "none", not forbidden_hit)
    enabled = [a["name"] for a in stack_cfg.get("agents", []) if a.get("enabled")]

    # 5. condition tool surface
    if args.condition == "OFF":
        ck.add("stack config agents enabled (must be NONE - dry baseline)", "none",
               ",".join(enabled) if enabled else "none", len(enabled) == 0)
        ck.add("driver tool surface (OFF sends no tools parameter at all)",
               "no integrations", "no integrations (by 21-run-run.py: OFF passes an empty list)", True)
    else:
        ck.add("stack config agents enabled (the execution's agent only)", args.agent_name,
               ",".join(enabled) if enabled else "none",
               enabled == [args.agent_name])
        tools = []
        err = ""
        try:
            tools = asyncio.run(list_agent_tools(stack_cfg, expected, run_dir, args.agent_name))
        except Exception as exc:
            err = f"{type(exc).__name__}: {exc}"
        # same derivation as the engine's _agent_tool_suffix():
        # 'extended-rlm-w1' -> '_w1'
        import re as _re
        short = args.agent_name.lower()
        if short.startswith("extended-rlm"):
            short = short[len("extended-rlm"):]
        short = _re.sub(r"[^a-z0-9]+", "_", short).strip("_")
        suffix = f"_{short}" if short else ""
        all_suffixed = bool(tools) and all(t.endswith(suffix) for t in tools)
        ck.add("agent MCP server starts and lists tools", ">=1 tool",
               f"{len(tools)} tools" + (f" ({err})" if err else ""), bool(tools))
        ck.add(f"every tool carries the agent suffix '{suffix}' (agent tools only)", True,
               f"{all_suffixed} ({', '.join(tools[:6])}{'...' if len(tools) > 6 else ''})", all_suffixed)
        has_rules = any(t.startswith("get_session_rules") for t in tools)
        has_ask = any(t.startswith("ask_knowledge_base") for t in tools)
        ck.add("layer tool set includes get_session_rules_* and ask_knowledge_base_*", True,
               f"rules={has_rules}, ask={has_ask}", has_rules and has_ask)
        # cloned KB must start EMPTY (skeleton only)
        ws = Path(stack_cfg["agents"][agent_names.index(args.agent_name)]["workspace"]) \
            if args.agent_name in agent_names else run_dir / "workspace"
        kb = ws / ".kb"
        md_files = [f for f in kb.rglob("*") if f.is_file() and f.suffix == ".md"] if kb.is_dir() else []
        extra = [str(f.relative_to(kb)) for f in md_files if f.name != "INDEX.md"]
        kb_empty = kb.is_dir() and not extra
        ck.add("cloned KB starts empty (skeleton INDEX.md only, no knowledge items)", True,
               f"{kb_empty} (extra items: {', '.join(extra) if extra else 'none'})", kb_empty)

    # 6. engine commit - RECORDED, not enforced (no freeze in Experiment B)
    head = ""
    try:
        head = subprocess.run(["git", "-C", expected["engineRepo"], "rev-parse", "HEAD"],
                              capture_output=True, text=True, timeout=30).stdout.strip()
    except Exception:
        pass
    ck.add("engine commit (recorded, not enforced - no freeze)", "(recorded only)", head, True, enforced=False)

    # 7. system prompt file
    sp = (V02 / "config" / "system-prompt-experiment-B.md").read_text(encoding="utf-8-sig")
    body = sp.split("\n---\n", 1)[1].strip() if "\n---\n" in sp else sp.strip()
    sp_ok = body.startswith(expected["systemPromptFirstSentence"])
    ck.add("system prompt file starts with the expected first sentence",
           expected["systemPromptFirstSentence"], f"match: {sp_ok}", sp_ok)

    failed = ck.failed()
    report = {
        "runDir": str(run_dir.resolve()), "condition": args.condition,
        "stackConfig": str(Path(args.stack_config).resolve()),
        "verifiedAt": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "passed": not failed,
        "checks": ck.items,
    }
    (run_dir / "verification-report.json").write_text(
        json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print()
    if not failed:
        print(f"VERIFICATION PASSED - the test program may start. Report: {run_dir / 'verification-report.json'}")
        sys.exit(0)
    print(f"VERIFICATION FAILED ({len(failed)} check(s)) - environment incident: journal it, fix, repeat.")
    sys.exit(1)


if __name__ == "__main__":
    main()
