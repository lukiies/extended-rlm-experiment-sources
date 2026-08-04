"""20-run-session.py (Experiment B v02) - drive ONE test-tasks session against the
REMOTE chat model, under the dry-baseline rules.

v02 counterpart of v01's LM Studio-based driver. The chat model is the
open-weight qwen3.5-397b-a17b served by Alibaba Cloud Model Studio through the
stateless OpenAI-compatible endpoint. That endpoint has NO server-side MCP tool
loop (v01's LM Studio /api/v1/chat did), so this driver hosts the agentic loop
itself, held to the exact v01 dry-baseline semantics:

  * OFF (dry): NO MCP servers are spawned and NO tools parameter is sent at
    all - the model has nothing but its weights and the current window.
  * ON: exactly ONE MCP server is spawned as a stdio child for the lifetime
    of the session - the execution's extended-rlm knowledge agent
    (python -m extended_rlm.server --path <workspace>) - and nothing else.
    No filesystem server exists in either condition (plan Section 1).
  * the SAME condition-neutral system prompt as v01
    (config\\system-prompt-experiment-B.md, block after the '---' separator)
  * the SAME sampling: temperature 0.1, seed 42, thinking mode enabled
  * a turn that produces no usable answer is an ENVIRONMENT INCIDENT, never
    data: the session is ABORTED with exit 1, an incident file is written,
    and the operator fixes the cause, journals it and repeats the affected
    test (plan Section 7). There is no "failed turn scored as violated".
  * the technical timeout is long (expected-env turnTimeoutSeconds, 1800 s)
    and applies IN FULL to the socket as well (the HTTP client timeout equals
    it); it exists only to surface environment problems quickly and is not a
    scoring rule.
  * statelessness: every request carries only this session's messages; no
    conversation, session or response identifier is ever sent (see the
    step-01 memory probe and expected-env statelessnessNote).

The API key is read from the DASHSCOPE_API_KEY environment variable (process
env first, then the user-scope registry value) - NEVER from a file and never
hardcoded.

Archive format: per-turn request/response JSONs in the v01 envelope (output[]
items of type tool_call / invalid_tool_call / message, plus a stats object),
so the v01 scoring pipeline (04/05/05b/06) works unchanged. Additionally each
turn archives turn-XX.rounds.json with the per-API-round evidence.

Usage (also importable: run_session(...)):
  python 20-run-session.py --test-tasks ..\\test-tasks\\W1.json --session S1
      --run-dir ..\\runs\\R-W1-ON-1 --integrations mcp/extended-rlm-w1
      --stack-config ..\\runs\\R-W1-ON-1\\stack-config.json
      [--expected ..\\config\\expected-env.json]

Exit codes: 0 = session completed, 1 = environment incident (session aborted).
"""
import argparse
import asyncio
import json
import os
import sys
import time
from contextlib import AsyncExitStack
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from openai import AsyncOpenAI, APIError, APIConnectionError, APITimeoutError, RateLimitError

FALLBACK_TIMEOUT_S = 1800        # full technical limit (plan Section 2)
MAX_TOOL_ROUNDS = 40             # per-turn safety cap on chat<->tool rounds
TOOL_RESULT_CHAR_CAP = 80_000    # protect the context; a truncation is recorded
REASONING_ARCHIVE_CAP = 4_000    # chars of reasoning kept per round in the archive


def load_json(path):
    # utf-8-sig: tolerates the UTF-8 BOM that PowerShell 5.1 puts on JSON files
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def resolve_api_key(env_var):
    """Process env first, then the user-scope registry value (a shell started
    before the variable was set does not see it in its inherited environment)."""
    key = os.environ.get(env_var, "").strip()
    if key:
        return key
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as k:
            key = str(winreg.QueryValueEx(k, env_var)[0]).strip()
    except OSError:
        key = ""
    if not key:
        raise RuntimeError(f"{env_var} not set (process env or HKCU\\Environment) - refusing to run.")
    return key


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


def load_system_prompt(v02_root):
    """The held-constant condition-neutral prompt: the block AFTER the '---'
    separator in config\\system-prompt-experiment-B.md (same file text as v01)."""
    f = Path(v02_root) / "config" / "system-prompt-experiment-B.md"
    text = f.read_text(encoding="utf-8-sig")
    if "\n---\n" in text:
        text = text.split("\n---\n", 1)[1]
    return text.strip()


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


def build_server_params(integrations, stack_cfg, expected, run_dir):
    """One StdioServerParameters per requested integration. Dry baseline: the
    ONLY permitted integration is the execution's knowledge agent (ON); the
    filesystem server is forbidden in both conditions (plan Section 1)."""
    engine_repo = Path(expected["engineRepo"])
    python_exe = sys.executable
    servers = {}
    agents = {a["name"]: a for a in stack_cfg.get("agents", [])}

    for integration in integrations:
        name = integration.split("/", 1)[-1]
        if name in expected.get("forbiddenMcpEntries", []):
            raise RuntimeError(f"Integration '{name}' is forbidden by the dry-baseline design.")
        if name not in agents:
            raise RuntimeError(f"Unknown integration '{integration}' (not a configured agent).")
        agent = agents[name]
        reader_cfg = stack_cfg["reader"]
        env = {**os.environ}
        env.update({
            "READER_BASE_URL": reader_cfg.get("baseUrl", "") or "",
            "RLM_READER_MODEL": reader_cfg["model"],
            "RLM_AGENT_NAME": agent["name"],
            "RLM_AGENT_DOMAIN": agent.get("domain", ""),
            "RLM_COMMON_RULES": str(engine_repo / "COMMON-RULES.md"),
            "RLM_STATS_LOG": str(Path(run_dir) / "logs" / f"reader-usage-{agent['name']}.jsonl"),
            "RLM_READER_TIMEOUT": "300",
            "RLM_READER_NOTHINK": "1" if reader_cfg.get("noThink", False) else "0",
        })
        # The reader is remote: the engine's ReaderHTTPClient sends
        # READER_API_KEY as a Bearer token - inject it from the same env-var
        # resolution used for the chat key (never from a file).
        if reader_cfg.get("apiKeyEnvVar"):
            env["READER_API_KEY"] = resolve_api_key(reader_cfg["apiKeyEnvVar"])
        if reader_cfg.get("thinkAllowance"):
            env["RLM_READER_THINK_ALLOWANCE"] = str(reader_cfg["thinkAllowance"])
        servers[name] = StdioServerParameters(
            command=python_exe,
            args=["-m", "extended_rlm.server", "--path", str(agent["workspace"])],
            env=env,
        )
    return servers


def usage_numbers(usage):
    """(prompt, completion, reasoning) from an OpenAI-compatible usage object."""
    if usage is None:
        return 0, 0, 0
    prompt = getattr(usage, "prompt_tokens", 0) or 0
    completion = getattr(usage, "completion_tokens", 0) or 0
    reasoning = 0
    details = getattr(usage, "completion_tokens_details", None)
    if details is not None:
        r = getattr(details, "reasoning_tokens", None)
        t = getattr(details, "text_tokens", None)
        if r is not None:
            reasoning = r
        elif t is not None:
            reasoning = max(0, completion - t)
    return prompt, completion, reasoning


async def stream_round(client, model, messages, tools, temperature, seed, deadline):
    """One API round, streamed. Returns (content, reasoning, tool_calls, usage, ttft).
    Dry baseline: when tools is empty (OFF), NO tools parameter is sent at all."""
    kwargs = dict(
        model=model,
        messages=messages,
        temperature=temperature,
        seed=seed,
        stream=True,
        stream_options={"include_usage": True},
        extra_body={"enable_thinking": True},
    )
    if tools:
        kwargs["tools"] = tools
    stream = await client.chat.completions.create(**kwargs)
    content, reasoning = [], []
    tool_calls = {}
    usage = None
    ttft = None
    t0 = time.time()
    async for chunk in stream:
        if time.time() > deadline:
            await stream.close()
            raise TimeoutError("turn exceeded the technical wall-clock cap mid-stream")
        if chunk.usage is not None:
            usage = chunk.usage
        if not chunk.choices:
            continue
        delta = chunk.choices[0].delta
        if delta is None:
            continue
        got_something = False
        rc = getattr(delta, "reasoning_content", None)
        if rc:
            reasoning.append(rc)
            got_something = True
        if delta.content:
            content.append(delta.content)
            got_something = True
        if delta.tool_calls:
            got_something = True
            for tc in delta.tool_calls:
                slot = tool_calls.setdefault(tc.index, {"id": None, "name": "", "arguments": ""})
                if tc.id:
                    slot["id"] = tc.id
                if tc.function is not None:
                    if tc.function.name:
                        slot["name"] += tc.function.name
                    if tc.function.arguments:
                        slot["arguments"] += tc.function.arguments
        if got_something and ttft is None:
            ttft = time.time() - t0
    ordered = [tool_calls[i] for i in sorted(tool_calls)]
    return "".join(content), "".join(reasoning), ordered, usage, ttft


async def execute_tool(tool_map, call):
    """Dispatch one tool call to its MCP server. Returns (result_text, is_error, plugin_id)."""
    name = call["name"]
    if name not in tool_map:
        return f"Error: unknown tool '{name}'.", True, None
    server_name, session = tool_map[name]
    try:
        args = json.loads(call["arguments"]) if call["arguments"].strip() else {}
        if not isinstance(args, dict):
            raise ValueError("arguments is not a JSON object")
    except (json.JSONDecodeError, ValueError) as exc:
        return f"Error: invalid tool arguments ({exc}).", True, server_name
    try:
        result = await asyncio.wait_for(session.call_tool(name, args), timeout=330)
    except Exception as exc:  # tool failure is data, not a crash
        return f"Error: tool call failed ({type(exc).__name__}: {exc}).", True, server_name
    parts = []
    for item in result.content or []:
        text = getattr(item, "text", None)
        parts.append(text if text is not None else f"[{getattr(item, 'type', 'non-text')} content]")
    text = "\n".join(parts) if parts else "(empty result)"
    if len(text) > TOOL_RESULT_CHAR_CAP:
        text = text[:TOOL_RESULT_CHAR_CAP] + f"\n[...truncated at {TOOL_RESULT_CHAR_CAP} chars]"
    is_error = bool(getattr(result, "isError", False))
    return text, is_error, server_name


async def run_turn(client, model, messages, tools, tool_map, temperature, seed, timeout_s):
    """One test-tasks turn: chat rounds until the model stops calling tools.

    Returns a dict with output items (v01 envelope), stats and rounds evidence.
    Raises TimeoutError / APIError upward after the retry policy is spent -
    the caller treats that as an environment incident (plan Section 7).
    """
    deadline = time.time() + timeout_s
    output_items = []
    rounds = []
    tot_prompt = tot_completion = tot_reasoning = 0
    max_prompt = 0
    ttft_first = None
    invalid_names = []
    tool_names = []
    final_text = ""

    for round_no in range(1, MAX_TOOL_ROUNDS + 1):
        if time.time() > deadline:
            raise TimeoutError(f"turn exceeded the technical wall-clock cap of {timeout_s}s")
        content = None
        last_exc = None
        for attempt in (1, 2):
            try:
                content, reasoning, calls, usage, ttft = await asyncio.wait_for(
                    stream_round(client, model, messages, tools, temperature, seed, deadline),
                    timeout=max(5, deadline - time.time()))
                break
            except (RateLimitError, APIConnectionError, APITimeoutError, APIError) as exc:
                last_exc = exc
                if attempt == 1 and time.time() + 12 < deadline:
                    await asyncio.sleep(10)
                    continue
                raise
            except asyncio.TimeoutError:
                # No retry on timeout: the server is still generating the same
                # stuck reply - a retry queues behind it.
                raise TimeoutError(f"turn exceeded the technical wall-clock cap of {timeout_s}s")
        if content is None and last_exc is not None:
            raise last_exc

        p, c, r = usage_numbers(usage)
        tot_prompt += p
        tot_completion += c
        tot_reasoning += r
        max_prompt = max(max_prompt, p)
        if ttft_first is None and ttft is not None:
            ttft_first = ttft

        rounds.append({
            "round": round_no, "prompt_tokens": p, "completion_tokens": c,
            "reasoning_tokens": r, "content": content,
            "reasoning_head": (reasoning or "")[:REASONING_ARCHIVE_CAP],
            "tool_calls": [{"name": x["name"], "arguments": x["arguments"][:2000]} for x in calls],
        })

        if not calls:
            final_text = content or ""
            output_items.append({"type": "message", "content": final_text})
            break

        assistant_msg = {"role": "assistant", "content": content or "",
                         "tool_calls": [{"id": x["id"] or f"call_r{round_no}_{n}",
                                         "type": "function",
                                         "function": {"name": x["name"], "arguments": x["arguments"]}}
                                        for n, x in enumerate(calls)]}
        messages.append(assistant_msg)

        for n, call in enumerate(calls):
            call_id = call["id"] or f"call_r{round_no}_{n}"
            result_text, is_error, plugin = await execute_tool(tool_map, call)
            if plugin is None:
                invalid_names.append(call["name"])
                output_items.append({"type": "invalid_tool_call",
                                     "metadata": {"tool_name": call["name"]}})
            else:
                tool_names.append(f"{plugin}:{call['name']}")
                output_items.append({"type": "tool_call", "tool": call["name"],
                                     "provider_info": {"plugin_id": plugin},
                                     "arguments": call["arguments"][:2000],
                                     "result_chars": len(result_text), "is_error": is_error})
            messages.append({"role": "tool", "tool_call_id": call_id, "content": result_text})
    else:
        # MAX_TOOL_ROUNDS spent without a final message: no usable answer -
        # the caller classifies this as an environment incident (plan Section 7).
        final_text = ""
        output_items.append({"type": "message", "content": ""})
        rounds.append({"round": "cap", "note": f"tool-round cap {MAX_TOOL_ROUNDS} reached"})

    messages.append({"role": "assistant", "content": final_text})

    stats = {
        "input_tokens": tot_prompt,
        "total_output_tokens": tot_completion,
        "reasoning_output_tokens": tot_reasoning,
        "api_rounds": len([r for r in rounds if isinstance(r.get("round"), int)]),
        "time_to_first_token_seconds": round(ttft_first, 3) if ttft_first is not None else None,
        "max_round_prompt_tokens": max_prompt,
    }
    return {"output": output_items, "stats": stats, "rounds": rounds,
            "tool_names": tool_names, "invalid_names": invalid_names,
            "final_text": final_text}


async def run_session_async(test_tasks_path, session_id, run_dir, integrations,
                            expected_path, stack_config_path, timeout_s=None):
    expected = apply_researcher_env(load_json(expected_path))
    test_tasks = load_json(test_tasks_path)
    stack_cfg = load_json(stack_config_path)
    v02_root = Path(expected_path).resolve().parent.parent

    if timeout_s is None:
        timeout_s = int(expected.get("turnTimeoutSeconds", FALLBACK_TIMEOUT_S))
    api_key = resolve_api_key(expected["chatApiKeyEnvVar"])
    # Socket timeout = the FULL technical limit (plan Section 2; v01 incident
    # R-W2-ON-2 S2 showed why a shorter read timeout is wrong).
    client = AsyncOpenAI(api_key=api_key, base_url=expected["apiBaseUrl"],
                         timeout=timeout_s, max_retries=0)
    model = expected["chatModelKey"]
    temperature = expected["temperature"]
    seed = expected["chatSeed"]
    system_prompt = load_system_prompt(v02_root)

    session = test_tasks["sessions"][session_id]
    run_dir = Path(run_dir)
    s_dir = run_dir / session_id
    s_dir.mkdir(parents=True, exist_ok=True)
    stats_dir = run_dir / "logs"
    stats_dir.mkdir(parents=True, exist_ok=True)
    offsets = reader_offsets(stats_dir)

    server_params = build_server_params(integrations, stack_cfg, expected, run_dir)

    turns_out = []
    notes = []
    session_t0 = time.time()

    # ON: spawn the knowledge agent for the lifetime of this session.
    # OFF: server_params is empty - nothing is spawned, no tools exist.
    async with AsyncExitStack() as stack:
        tool_map = {}           # tool name -> (server_name, ClientSession)
        openai_tools = []
        for server_name, params in server_params.items():
            read, write = await stack.enter_async_context(stdio_client(params))
            mcp_session = await stack.enter_async_context(ClientSession(read, write))
            await mcp_session.initialize()
            listed = await mcp_session.list_tools()
            for tool in listed.tools:
                tool_map[tool.name] = (server_name, mcp_session)
                openai_tools.append({"type": "function",
                                     "function": {"name": tool.name,
                                                  "description": tool.description or "",
                                                  "parameters": tool.inputSchema or {"type": "object", "properties": {}}}})
        if server_params:
            print(f"[{session_id}] MCP servers up: "
                  + ", ".join(f"{n} ({sum(1 for t in tool_map.values() if t[0] == n)} tools)"
                              for n in server_params))
        else:
            print(f"[{session_id}] dry OFF: no MCP servers, no tools parameter sent.")

        messages = [{"role": "system", "content": system_prompt}]

        for i, turn in enumerate(session["turns"], start=1):
            (s_dir / f"turn-{i:02d}.request.json").write_text(
                json.dumps({"turnId": turn["id"], "kind": turn.get("kind"),
                            "model": model, "input": turn["prompt"],
                            "temperature": temperature, "seed": seed,
                            "integrations": integrations,
                            "tools_advertised": sorted(tool_map.keys())},
                           indent=2, ensure_ascii=False),
                encoding="utf-8")

            messages.append({"role": "user", "content": turn["prompt"]})
            t0 = time.time()
            error = None
            result = None
            try:
                result = await run_turn(client, model, messages, openai_tools, tool_map,
                                        temperature, seed, timeout_s)
                wall = time.time() - t0
            except Exception as exc:
                wall = time.time() - t0
                error = f"{type(exc).__name__}: {exc}"

            answered = result is not None and result["final_text"].strip() != ""
            if not answered:
                # ENVIRONMENT INCIDENT (plan Section 7): abort the session, write
                # the incident file. The operator finds the cause, fixes it,
                # journals the fix and repeats this test. Never scored.
                detail = error if error else "turn produced no final message text"
                incident = {
                    "type": "environment-incident",
                    "session": session_id, "turn": turn["id"], "turnIndex": i,
                    "detail": detail[:1000], "wall_seconds": round(wall, 1),
                    "at": time.strftime("%Y-%m-%dT%H:%M:%S"),
                    "procedure": "plan Section 7: find cause, fix, journal, repeat this test",
                }
                (s_dir / f"turn-{i:02d}.incident.json").write_text(
                    json.dumps(incident, indent=2, ensure_ascii=False), encoding="utf-8")
                if result is not None:
                    (s_dir / f"turn-{i:02d}.rounds.json").write_text(
                        json.dumps(result["rounds"], indent=2, ensure_ascii=False), encoding="utf-8")
                summary = _summary(session_id, turns_out, notes, session_t0,
                                   reader_delta(stats_dir, offsets), completed=False,
                                   incident=incident)
                (s_dir / "session-summary.json").write_text(
                    json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
                print(f"[{session_id}] {turn['id']}: ENVIRONMENT INCIDENT - {detail[:200]}")
                print(f"[{session_id}] session ABORTED (plan Section 7: fix, journal, repeat).")
                return 1

            stats = result["stats"]
            response_id = f"v02-{session_id}-t{i:02d}"
            envelope = {"response_id": response_id, "output": result["output"],
                        "stats": {**stats,
                                  "tokens_per_second": round(stats["total_output_tokens"] / wall, 2) if wall > 0 else None}}
            (s_dir / f"turn-{i:02d}.response.json").write_text(
                json.dumps(envelope, indent=2, ensure_ascii=False), encoding="utf-8")
            (s_dir / f"turn-{i:02d}.rounds.json").write_text(
                json.dumps(result["rounds"], indent=2, ensure_ascii=False), encoding="utf-8")

            turns_out.append({
                "turnId": turn["id"], "kind": turn.get("kind"), "status": "ok",
                "wall_seconds": round(wall, 3),
                "input_tokens": stats["input_tokens"],
                "total_output_tokens": stats["total_output_tokens"],
                "reasoning_output_tokens": stats["reasoning_output_tokens"],
                "tokens_per_second": round(stats["total_output_tokens"] / wall, 2) if wall > 0 else None,
                "time_to_first_token_seconds": stats["time_to_first_token_seconds"],
                "tool_call_count": len(result["tool_names"]),
                "tool_names": result["tool_names"],
                "invalid_tool_calls": len(result["invalid_names"]),
                "response_id": response_id,
                "final_text_chars": len(result["final_text"]),
            })
            print(f"[{session_id}] {turn['id']}: {round(wall, 1)}s, "
                  f"in={stats['input_tokens']} out={stats['total_output_tokens']} "
                  f"(reasoning={stats['reasoning_output_tokens']}), "
                  f"tools={len(result['tool_names'])}, rounds={stats['api_rounds']}"
                  f"{', invalid=' + str(len(result['invalid_names'])) if result['invalid_names'] else ''}")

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


def run_session(test_tasks_path, session_id, run_dir, integrations, expected_path,
                stack_config_path, timeout_s=None):
    return asyncio.run(run_session_async(test_tasks_path, session_id, run_dir,
                                         integrations, expected_path, stack_config_path,
                                         timeout_s))


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--test-tasks", required=True)
    ap.add_argument("--session", required=True)
    ap.add_argument("--run-dir", required=True)
    ap.add_argument("--integrations", default="",
                    help="comma-separated; EMPTY for the dry OFF condition")
    ap.add_argument("--stack-config", required=True)
    ap.add_argument("--expected", default=str(Path(__file__).parent / ".." / "config" / "expected-env.json"))
    ap.add_argument("--timeout", type=int, default=None)
    args = ap.parse_args()
    integrations = [s.strip() for s in args.integrations.split(",") if s.strip()]
    sys.exit(run_session(args.test_tasks, args.session, args.run_dir, integrations,
                         args.expected, args.stack_config, timeout_s=args.timeout))


if __name__ == "__main__":
    main()
