"""A stand-in for the `claude` and `codex` programs, for tests. SPDX-License-Identifier: GPL-3.0-or-later

    python fake_program.py <record file> claude|codex [mode] <the real flags...>

It writes what it was given (its arguments, its input, the names in its environment, the files in its folder) to the
record file, and prints what the real program is documented to print. It talks to nobody.
mode: ok (default), signed_out, key_login, garbage, plan_limit, or allowance=<a JSON file>, which is what `codex app-server`
then says is left of the plan. Asking that is not a send, so it is not written to the record file.
"""
import json
import os
import sys

record, kind, rest = sys.argv[1], sys.argv[2], sys.argv[3:]
mode = "ok"
if rest and rest[0] in ("ok", "signed_out", "key_login", "garbage", "plan_limit") or rest and rest[0].startswith("allowance="): mode, rest = rest[0], rest[1:]
if kind == "claude" and rest == ["auth", "status", "--json"]:
    print(json.dumps({"loggedIn": mode != "signed_out", "authMethod": "api_key" if mode == "key_login" else "claude.ai"}))
    sys.exit(1 if mode == "signed_out" else 0)
if kind == "codex" and rest == ["app-server"]:
    left = {"rateLimits": {"primary": {"usedPercent": 10, "windowDurationMins": 300}, "credits": {"hasCredits": True, "unlimited": False}}}
    if mode.startswith("allowance="):
        with open(mode[10:], encoding="utf-8") as f: left = json.load(f)
    if left == "old program": sys.exit(2)
    for line in sys.stdin:
        asked = json.loads(line)
        if left == "silent": continue
        if asked.get("method") == "initialize": print(json.dumps({"id": asked["id"], "result": {}}), flush=True)
        if asked.get("method") == "model/list" and left != "refused":        # the form Codex 0.180.0 gives, cut short (Dec 26, 2026)
            rows = [("gpt-6.2-sol", "GPT-6.2-Sol", False, False), ("gpt-6.3-astra", "GPT-6.3-Astra", False, True), ("secret", "Secret", True, False)]
            print(json.dumps({"id": asked["id"], "result": {"data": [dict(id=m, model=m, displayName=n, hidden=h, isDefault=d) for m, n, h, d in rows]}}), flush=True)
        if asked.get("method") == "account/rateLimits/read":
            print(json.dumps({"method": "remoteControl/status/changed", "params": {}}), flush=True)       # the real one says this first
            print(json.dumps({"id": asked["id"], "error": {"code": -32600}} if left == "refused" else {"id": asked["id"], "result": left}), flush=True)
    sys.exit(0)
is_status = kind == "codex" and rest[:2] == ["login", "status"]
text = "" if is_status else sys.stdin.read()
if not is_status:
    with open(record, "w", encoding="utf-8") as f:
        # The names of the environment only: a value is never written down.
        json.dump({"args": rest, "input": text, "env_names": sorted(os.environ), "cwd": os.getcwd(), "files": sorted(os.listdir("."))}, f)

if mode == "plan_limit" and not is_status:
    event = ({"is_error": True, "result": "Usage limit reached"} if kind == "claude"
             else {"type": "turn.failed", "error": {"message": "usage_limit_reached"}})
    print(json.dumps(event))
    sys.exit(1)

if kind == "claude":
    if mode == "garbage": print("this is not json"); sys.exit(0)
    if mode == "signed_out":
        print(json.dumps({"type": "result", "subtype": "success", "is_error": True, "result": "Not logged in · Please run /login"})); sys.exit(1)
    print(json.dumps({"type": "result", "subtype": "success", "is_error": False, "result": "ready",
                      "usage": {"input_tokens": 12, "cache_creation_input_tokens": 300, "cache_read_input_tokens": 8000, "output_tokens": 4},
                      "total_cost_usd": 0.0123, "session_id": "stand-in"}))
elif is_status:
    if mode == "signed_out": print("Not logged in"); sys.exit(1)
    print("Logged in using an API key" if mode == "key_login" else "Logged in using ChatGPT")
else:
    if mode == "garbage": print("this is not json"); sys.exit(0)
    print(json.dumps({"type": "thread.started", "thread_id": "stand-in"}))
    print(json.dumps({"type": "turn.started"}))
    print(json.dumps({"type": "item.completed", "item": {"id": "item_0", "type": "reasoning", "text": "thinking"}}))
    print(json.dumps({"type": "item.completed", "item": {"id": "item_1", "type": "agent_message", "text": "ready"}}))
    print(json.dumps({"type": "turn.completed", "usage": {"input_tokens": 2400, "cached_input_tokens": 2000, "output_tokens": 6, "reasoning_output_tokens": 0}}))
