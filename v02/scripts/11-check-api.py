"""11-check-api.py (Experiment B v02) - internal building block of step 00: check
the Alibaba Cloud Model Studio OpenAI-compatible API contract BEFORE any test
traffic. Verifies every API behaviour the v02 test program and the engine's
remote reader rely on:

  P1  key resolution (process env, then user-scope registry; value never printed)
  P2  GET /models lists BOTH engine models (chat 397B + reader 27B)
  P3  chat: STREAMING completion with enable_thinking=true returns
      reasoning_content deltas, content deltas and a usage object; seed accepted
  P4  chat: tool-calling round trip (tool_call streamed, tool result accepted,
      final answer uses it)
  P5  reader path: NON-streaming /chat/completions on the reader model (the
      engine's ReaderHTTPClient shape: temperature 0.0) returns clean content

Writes ..\\probes\\check-api-report.json. Exit 0 only if P1-P5 pass.

Usage:  python 11-check-api.py
"""
import asyncio
import json
import os
import sys
import time
from pathlib import Path

import httpx
from openai import AsyncOpenAI

V02 = Path(__file__).resolve().parent.parent


def load_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def resolve_api_key(env_var):
    key = os.environ.get(env_var, "").strip()
    if key:
        return key, "process env"
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as k:
            return str(winreg.QueryValueEx(k, env_var)[0]).strip(), "user registry"
    except OSError:
        return "", "not found"


def apply_researcher_env(expected):
    """Researcher settings from the kit-root .env file (copy .env.example).
    Same resolution as 20-run-session.py: ENGINE_REPO overrides engineRepo,
    keys (LM_API_TOKEN included) are exported to the process environment,
    READER_API_KEY defaults to LM_API_TOKEN, empty values fall back to the
    system environment. Configuration resolution only."""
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


async def main():
    expected = apply_researcher_env(load_json(V02 / "config" / "expected-env.json"))
    base = expected["apiBaseUrl"]
    chat_model = expected["chatModelKey"]
    reader_model = expected["readerModel"]
    results = []

    def record(pid, name, ok, detail):
        results.append({"probe": pid, "name": name, "ok": ok, "detail": detail})
        print(f"  [{'PASS' if ok else 'FAIL'}] {pid} {name}: {detail}")

    # P1 key
    key, source = resolve_api_key(expected["chatApiKeyEnvVar"])
    record("P1", "API key resolution", bool(key), f"source={source}, length={len(key)}")
    if not key:
        _write(results)
        sys.exit(1)

    client = AsyncOpenAI(api_key=key, base_url=base, timeout=180, max_retries=0)

    # P2 models
    try:
        models = [m.id async for m in client.models.list()]
        chat_ok = chat_model in models
        reader_ok = reader_model in models
        record("P2", "models served", chat_ok and reader_ok,
               f"chat {chat_model}={'yes' if chat_ok else 'NO'}, reader {reader_model}={'yes' if reader_ok else 'NO'} "
               f"({len(models)} models listed)")
    except Exception as exc:
        record("P2", "models served", False, f"{type(exc).__name__}: {exc}")
        _write(results)
        sys.exit(1)

    # P3 streaming + thinking + seed + usage
    try:
        t0 = time.time()
        stream = await client.chat.completions.create(
            model=chat_model,
            messages=[{"role": "user", "content": "What is 17*23? Reply with the number only."}],
            temperature=expected["temperature"], seed=expected["chatSeed"],
            stream=True, stream_options={"include_usage": True},
            extra_body={"enable_thinking": True})
        content, reasoning, usage = [], [], None
        async for chunk in stream:
            if chunk.usage:
                usage = chunk.usage
            if chunk.choices:
                d = chunk.choices[0].delta
                if d is not None:
                    rc = getattr(d, "reasoning_content", None)
                    if rc:
                        reasoning.append(rc)
                    if d.content:
                        content.append(d.content)
        wall = round(time.time() - t0, 1)
        text = "".join(content).strip()
        ok = ("391" in text) and usage is not None
        record("P3", "chat streaming + thinking + seed + usage", ok,
               f"answer='{text[:40]}', reasoning_chars={len(''.join(reasoning))}, "
               f"usage={'present' if usage else 'MISSING'} "
               f"(in={getattr(usage, 'prompt_tokens', '?')}, out={getattr(usage, 'completion_tokens', '?')}), {wall}s")
    except Exception as exc:
        record("P3", "chat streaming + thinking + seed + usage", False, f"{type(exc).__name__}: {exc}")

    # P4 tool round trip
    try:
        tools = [{"type": "function", "function": {
            "name": "get_project_codename",
            "description": "Returns the secret codename of the current project.",
            "parameters": {"type": "object", "properties": {}}}}]
        messages = [{"role": "user", "content": "Use the get_project_codename tool, then tell me the codename."}]
        stream = await client.chat.completions.create(
            model=chat_model, messages=messages, tools=tools,
            temperature=expected["temperature"], seed=expected["chatSeed"],
            stream=True, stream_options={"include_usage": True},
            extra_body={"enable_thinking": True})
        calls = {}
        async for chunk in stream:
            if chunk.choices and chunk.choices[0].delta and chunk.choices[0].delta.tool_calls:
                for tc in chunk.choices[0].delta.tool_calls:
                    slot = calls.setdefault(tc.index, {"id": None, "name": "", "arguments": ""})
                    if tc.id:
                        slot["id"] = tc.id
                    if tc.function and tc.function.name:
                        slot["name"] += tc.function.name
                    if tc.function and tc.function.arguments:
                        slot["arguments"] += tc.function.arguments
        got_call = bool(calls) and list(calls.values())[0]["name"] == "get_project_codename"
        final = ""
        if got_call:
            call = list(calls.values())[0]
            call_id = call["id"] or "call_0"
            messages.append({"role": "assistant", "content": "",
                             "tool_calls": [{"id": call_id, "type": "function",
                                             "function": {"name": call["name"], "arguments": call["arguments"] or "{}"}}]})
            messages.append({"role": "tool", "tool_call_id": call_id, "content": "SILVERPINE"})
            stream2 = await client.chat.completions.create(
                model=chat_model, messages=messages, tools=tools,
                temperature=expected["temperature"], seed=expected["chatSeed"],
                stream=True, stream_options={"include_usage": True},
                extra_body={"enable_thinking": True})
            parts = []
            async for chunk in stream2:
                if chunk.choices and chunk.choices[0].delta and chunk.choices[0].delta.content:
                    parts.append(chunk.choices[0].delta.content)
            final = "".join(parts)
        ok = got_call and "SILVERPINE" in final.upper()
        record("P4", "tool-calling round trip", ok,
               f"tool_call={'yes' if got_call else 'NO'}, final_uses_result={'yes' if 'SILVERPINE' in final.upper() else 'NO'}")
    except Exception as exc:
        record("P4", "tool-calling round trip", False, f"{type(exc).__name__}: {exc}")

    # P5 reader path (exact ReaderHTTPClient shape: non-streaming, temperature 0.0)
    try:
        t0 = time.time()
        r = httpx.post(f"{base}/chat/completions",
                       headers={"Content-Type": "application/json", "Authorization": f"Bearer {key}"},
                       json={"model": reader_model, "max_tokens": 400,
                             "messages": [{"role": "user", "content":
                                           "Extract the answer from this text: 'The TTL is 3600 seconds.' "
                                           "What is the TTL? Answer in one short sentence."}],
                             "temperature": 0.0, "stream": False},
                       timeout=180)
        wall = round(time.time() - t0, 1)
        r.raise_for_status()
        data = r.json()
        msg = (data.get("choices") or [{}])[0].get("message") or {}
        text = (msg.get("content") or "").strip()
        usage = data.get("usage") or {}
        inline_think = "<think>" in text
        ok = "3600" in text and not inline_think
        record("P5", "reader path (engine ReaderHTTPClient shape)", ok,
               f"answer='{text[:60]}', inline_think={inline_think}, out={usage.get('completion_tokens')}, {wall}s")
    except Exception as exc:
        record("P5", "reader path", False, f"{type(exc).__name__}: {exc}")

    _write(results)
    passed = all(r["ok"] for r in results)
    print(f"\nAPI CHECK {'PASSED' if passed else 'FAILED'} ({sum(1 for r in results if r['ok'])}/{len(results)})")
    sys.exit(0 if passed else 1)


def _write(results):
    out = V02 / "probes"
    out.mkdir(parents=True, exist_ok=True)
    (out / "check-api-report.json").write_text(
        json.dumps({"generatedAt": time.strftime("%Y-%m-%dT%H:%M:%S"), "probes": results},
                   indent=2, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    asyncio.run(main())
