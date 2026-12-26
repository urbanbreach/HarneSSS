#!/usr/bin/env python3
"""Validate the versioned JSON event schema, golden fixtures, and live output."""

from __future__ import annotations

import json
import os
import pathlib
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
SCHEMA_PATH = ROOT / "evidence" / "phase12" / "json-events-v2.schema.json"
FIXTURE_DIR = ROOT / "evidence" / "phase12" / "json-events"

TYPES = {
    "string": str,
    "number": (int, float),
    "boolean": bool,
    "object": dict,
    "array": list,
}


def fail(message: str, failures: list[str]) -> None:
    failures.append(message)


def validate_record(record: object, events: dict, where: str, failures: list[str]) -> str | None:
    if not isinstance(record, dict):
        fail(f"{where}: record is not a JSON object", failures)
        return None
    event_type = record.get("type")
    if not isinstance(event_type, str) or not event_type:
        fail(f"{where}: missing string type", failures)
        return None
    spec = events.get(event_type)
    if spec is None:
        fail(f"{where}: unknown event type {event_type!r}", failures)
        return event_type
    required = spec.get("required", [])
    fields = spec.get("fields", {})
    for key in required:
        if key not in record:
            fail(f"{where}: {event_type} missing required field {key!r}", failures)
    for key, kind in fields.items():
        if key not in record:
            continue
        value = record[key]
        expected = TYPES.get(kind)
        if expected is None:
            continue
        if kind == "number" and isinstance(value, bool):
            fail(f"{where}: {event_type}.{key} is boolean, expected number", failures)
            continue
        if not isinstance(value, expected):
            fail(f"{where}: {event_type}.{key} has {type(value).__name__}, expected {kind}", failures)
    return event_type


def validate_fixture(path: pathlib.Path, events: dict, seen: set[str], failures: list[str]) -> int:
    raw = path.read_bytes()
    label = str(path.relative_to(ROOT))
    if not raw:
        fail(f"{label}: empty fixture", failures)
        return 0
    if b"\r" in raw:
        fail(f"{label}: CR byte in LF-delimited fixture", failures)
    if not raw.endswith(b"\n"):
        fail(f"{label}: fixture must end with LF", failures)
    count = 0
    for number, line in enumerate(raw.decode("utf-8").split("\n")[:-1], 1):
        where = f"{label}:{number}"
        if not line:
            fail(f"{where}: blank line", failures)
            continue
        try:
            record = json.loads(line)
        except json.JSONDecodeError as error:
            fail(f"{where}: invalid JSON: {error}", failures)
            continue
        event_type = validate_record(record, events, where, failures)
        if event_type is not None:
            seen.add(event_type)
        if record.get("type") == "session" and record.get("version") != 2:
            fail(f"{where}: session version must be 2", failures)
        count += 1
    return count


def validate_live(harness: pathlib.Path, events: dict, failures: list[str]) -> tuple[int, int]:
    checks = 0
    with tempfile.TemporaryDirectory(prefix="harness-json-v2-") as temp:
        pathlib.Path(temp, "LICENSE").write_text("MIT\n")
        env = os.environ.copy()
        env["PWD"] = temp
        try:
            result = subprocess.run(
                [str(harness), "--mode", "json-v2", "--fake", "--yes", "--no-session", "inspect"],
                cwd=temp,
                env=env,
                capture_output=True,
                text=True,
                timeout=30,
            )
        except (OSError, subprocess.TimeoutExpired) as error:
            fail(f"live harness: {error}", failures)
            return checks, 0
        checks += 1
        if result.returncode != 0:
            fail(f"live harness: exit {result.returncode}: {result.stderr[:200]}", failures)
            return checks, 0
        if any(line.startswith("{") for line in result.stderr.splitlines()):
            fail("live harness: JSON appeared on stderr", failures)
        count = 0
        types: set[str] = set()
        for number, line in enumerate(result.stdout.splitlines(), 1):
            if not line:
                continue
            try:
                record = json.loads(line)
            except json.JSONDecodeError as error:
                fail(f"live harness:{number}: invalid JSON: {error}", failures)
                continue
            event_type = validate_record(record, events, f"live harness:{number}", failures)
            if event_type is not None:
                types.add(event_type)
            count += 1
        checks += count
        if "session" not in types:
            fail("live harness: no session header event", failures)
        checks += 1
        return checks, count


def main() -> int:
    harness: pathlib.Path | None = None
    json_output = False
    for argument in sys.argv[1:]:
        if argument == "--json":
            json_output = True
        elif argument.startswith("-"):
            print(f"unknown option: {argument}", file=sys.stderr)
            return 2
        else:
            harness = pathlib.Path(argument).resolve()
    failures: list[str] = []
    try:
        schema = json.loads(SCHEMA_PATH.read_text())
    except (OSError, json.JSONDecodeError) as error:
        print(f"schema load failed: {error}", file=sys.stderr)
        return 1
    if schema.get("format_version") != 2:
        fail("schema format_version must be 2", failures)
    events = schema.get("events", {})
    seen: set[str] = set()
    fixtures = sorted(FIXTURE_DIR.glob("*.jsonl"))
    if not fixtures:
        fail("no JSONL fixtures found", failures)
    checks = 3 if isinstance(events, dict) and events else 0
    fixture_lines = 0
    for path in fixtures:
        fixture_lines += validate_fixture(path, events, seen, failures)
        checks += 1
    checks += fixture_lines
    if isinstance(events, dict):
        missing = sorted(set(events) - seen)
        checks += 1
        if missing:
            fail(f"fixture coverage missing: {', '.join(missing)}", failures)
    if harness is None:
        default = ROOT / "harness"
        if default.exists():
            harness = default
    live_lines = 0
    if harness is not None:
        if not harness.exists():
            fail(f"harness not found: {harness}", failures)
        else:
            live_checks, live_lines = validate_live(harness, events, failures)
            checks += live_checks
    result = {
        "ok": not failures,
        "checks": checks,
        "events_defined": len(events) if isinstance(events, dict) else 0,
        "fixture_files": len(fixtures),
        "fixture_lines": fixture_lines,
        "live_lines": live_lines,
        "failures": failures,
    }
    if json_output:
        print(json.dumps(result, indent=2, sort_keys=True))
    elif failures:
        for failure in failures:
            print(f"FAIL: {failure}", file=sys.stderr)
        print(f"json events v2: {len(failures)} failures")
    else:
        print(
            f"ok: json events v2: {result['events_defined']} event types, "
            f"{result['fixture_files']} fixture files, {result['fixture_lines']} fixture lines, "
            f"{result['live_lines']} live lines"
        )
    return 0 if not failures else 1


if __name__ == "__main__":
    raise SystemExit(main())
