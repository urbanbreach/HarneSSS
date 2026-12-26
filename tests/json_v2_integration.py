#!/usr/bin/env python3
"""JSONL v2 headless event stream integration checks."""
import json
import os
import subprocess
import sys
import tempfile

binary = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else "./harness")
failures = 0
checks = 0


def check(name, cond, detail=""):
    global failures, checks
    checks += 1
    if cond:
        print(f"ok: {name}")
    else:
        failures += 1
        print(f"FAIL: {name} {detail}", file=sys.stderr)


def run(ws, args, env_extra=None):
    env = os.environ.copy()
    env["PWD"] = ws
    if env_extra:
        env.update(env_extra)
    return subprocess.run([binary] + args, cwd=ws, env=env, capture_output=True, timeout=60)


with tempfile.TemporaryDirectory() as tmp:
    ws = tempfile.mkdtemp(dir=tmp)
    with open(os.path.join(ws, "LICENSE"), "w") as fh:
        fh.write("MIT\n")
    args = ["--mode", "json-v2", "--fake", "--yes", "--no-session", "inspect"]
    result = run(ws, args)
    check("exit zero", result.returncode == 0, result.stderr.decode())
    check("empty stderr", result.stderr == b"", result.stderr.decode())
    lines = result.stdout.decode().splitlines()
    try:
        events = [json.loads(line) for line in lines]
    except Exception as exc:
        events = []
        check("valid jsonl", False, str(exc))
    check("all lines valid json", len(events) == len(lines) and len(lines) > 0)
    check("session header first",
          events and events[0].get("type") == "session" and events[0].get("version") == 2,
          str(events[:1]))
    check("session header cwd", events and events[0].get("cwd") == ws, str(events[:1]))
    kinds = [e.get("type") for e in events]
    for expected in ["agent_start", "message_start", "message_end", "turn_start",
                     "message_update", "tool_execution_end", "turn_end", "agent_end", "agent_settled"]:
        check(f"has {expected}", expected in kinds, str(kinds))
    updates = [e for e in events if e.get("type") == "message_update"]
    deltas = [u.get("assistantMessageEvent", {}) for u in updates if u.get("assistantMessageEvent", {}).get("type") == "text_delta"]
    check("text deltas present", any(d.get("delta") == "Reading" for d in deltas) and any(d.get("delta") == "Done" for d in deltas), str(deltas))
    tools = [e for e in events if e.get("type") == "tool_execution_end"]
    check("tool result present", len(tools) >= 1 and tools[0].get("result", {}).get("content", [{}])[0].get("text") == "MIT\n", str(tools))
    final = [e for e in events if e.get("type") == "message_end" and e.get("message", {}).get("role") == "assistant"]
    check("final assistant message", final and final[-1]["message"]["content"] == "Done", str(final))
    check("settled not aborted", events[-1].get("type") == "agent_settled" and events[-1].get("aborted") is False, str(events[-1:]))
    initial_queues = [e for e in events if e.get("type") == "queue_update"]
    check("initial queue_update shape",
          events[1].get("type") == "queue_update"
          and initial_queues[0] == {"type": "queue_update", "steering": [], "followUp": []},
          str(events[:2]))

    queued = run(ws, ["--mode", "json-v2", "--fake", "--yes", "--no-session",
                      "--steer", "change direction", "--steer=later",
                      "--follow-up", "summarize", "inspect"])
    check("queued json-v2 exit zero", queued.returncode == 0 and queued.stderr == b"",
          str(queued.returncode) + queued.stderr.decode())
    queued_events = [json.loads(line) for line in queued.stdout.decode().splitlines()]
    queue_updates = [
        (e.get("steering"), e.get("followUp"))
        for e in queued_events
        if e.get("type") == "queue_update"
    ]
    check("queue updates reflect steering-before-follow-up drain",
          queue_updates == [
              (["change direction", "later"], ["summarize"]),
              (["later"], ["summarize"]),
              ([], ["summarize"]),
              ([], []),
          ],
          str(queue_updates))
    queued_users = [
        e.get("message", {}).get("content")
        for e in queued_events
        if e.get("type") == "message_end" and e.get("message", {}).get("role") == "user"
    ]
    check("queued user prompts preserve order",
          queued_users == ["inspect", "change direction", "later", "summarize"],
          str(queued_users))
    check("queued run settles cleanly",
          queued_events[-1].get("type") == "agent_settled" and queued_events[-1].get("aborted") is False,
          str(queued_events[-1:]))
    missing_steer = run(ws, ["--mode", "json-v2", "--fake", "--yes", "--no-session", "--steer"])
    check("json-v2 missing steer value rejected",
          missing_steer.returncode == 2 and b"usage:" in missing_steer.stderr, missing_steer)
    overflow_flags = []
    for index in range(17):
        overflow_flags += ["--steer", str(index)]
    overflow = run(ws, ["--mode", "json-v2", "--fake", "--yes", "--no-session"] + overflow_flags + ["inspect"])
    check("json-v2 bounded queue rejected",
          overflow.returncode == 2 and b"usage:" in overflow.stderr, overflow)

    alias = run(ws, ["ask", "--mode", "json-v2", "--fake", "--yes", "--no-session", "inspect"])
    check("ask alias exit zero", alias.returncode == 0, alias.stderr.decode())
    alias_events = [json.loads(line) for line in alias.stdout.decode().splitlines()]
    check("ask alias session header", alias_events and alias_events[0].get("type") == "session" and alias_events[0].get("version") == 2)

    session_root = os.path.join(tmp, "sessions")
    session_run = run(ws, ["--mode", "json-v2", "--fake", "--yes", "--session", "demo", "--session-dir", session_root, "inspect"])
    check("session run exit zero", session_run.returncode == 0, session_run.stderr.decode())
    session_events = [json.loads(line) for line in session_run.stdout.decode().splitlines()]
    check("session header id", session_events and session_events[0].get("id") == "demo", str(session_events[:1]))
    session_dir = os.path.join(session_root, "demo")
    log_path = os.path.join(session_dir, "session.log")
    check("session log persisted", os.path.isfile(log_path), log_path)
    meta_path = os.path.join(session_dir, "meta.json")
    check("session meta persisted", os.path.isfile(meta_path), meta_path)
    if os.path.isfile(meta_path):
        meta = json.load(open(meta_path))
        check("meta cwd matches", meta.get("cwd") == ws, str(meta))
    bad = run(ws, ["--mode", "json-v2", "--fake", "--resume", "inspect"])
    check("resume without session rejected", bad.returncode == 2 and b"usage:" in bad.stderr, str(bad.returncode) + bad.stderr.decode())
    flagged = run(ws, ["--mode", "json-v2", "--fake", "--yes", "--no-session",
                       "--system-prompt", "JSON-SYSTEM", "--append-system-prompt=EXTRA", "--no-context-files", "inspect"])
    flagged_events = [json.loads(line) for line in flagged.stdout.decode().splitlines()]
    check("json-v2 system prompt flags accepted",
          flagged.returncode == 0 and flagged.stderr == b""
          and any(e.get("type") == "agent_settled" for e in flagged_events),
          (flagged.returncode, flagged.stderr, flagged_events[-2:]))
    bad_flags = run(ws, ["--mode", "json-v2", "--fake", "--yes", "--no-session",
                         "--append-system-prompt", "one", "--append-system-prompt", "two", "inspect"])
    check("json-v2 duplicate append prompt rejected",
          bad_flags.returncode == 2 and b"usage:" in bad_flags.stderr, bad_flags)

print(f"checks={checks} failures={failures}")
sys.exit(1 if failures else 0)
