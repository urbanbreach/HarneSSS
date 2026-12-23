#!/usr/bin/env python3
"""Integration checks for core/native reachability roots and delegation."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time


def run(binary, *args, env=None):
    started = time.perf_counter_ns()
    completed = subprocess.run([str(binary), *args], text=True, capture_output=True, env=env, timeout=20)
    wall_ns = time.perf_counter_ns() - started
    try:
        payload = json.loads(completed.stdout) if completed.stdout else None
    except json.JSONDecodeError:
        payload = {"invalid_stdout": completed.stdout}
    return completed, payload, wall_ns


def canonical_success(payload):
    return isinstance(payload, dict) and set(payload) == {"matches", "truncated"} and isinstance(payload["matches"], list)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("harness", type=Path)
    parser.add_argument("native", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    harness = args.harness.resolve()
    native = args.native.resolve()
    checks = []
    os.environ.pop("HARNESS_NATIVE_DELEGATING", None)

    def check(name, condition, detail):
        checks.append({"name": name, "ok": bool(condition), "detail": detail})
        print(f"{'ok' if condition else 'FAIL'}: {name}")

    for command in (("--version",), ("--help",), ("status", "--json")):
        core, _, _ = run(harness, *command)
        direct, _, _ = run(native, *command)
        check(f"non-search identity {' '.join(command)}",
              (core.returncode, core.stdout, core.stderr) == (direct.returncode, direct.stdout, direct.stderr),
              {"core": [core.returncode, core.stdout, core.stderr],
               "native": [direct.returncode, direct.stdout, direct.stderr]})

    with tempfile.TemporaryDirectory(prefix="harness modular search ") as temporary:
        root = Path(temporary)
        (root / "a.txt").write_text("foo12\n")
        base = ["search", "--workspace", str(root), "--pattern", "foo[0-9]+", "--yes", "--json"]
        env = os.environ.copy()
        env["HARNESS_NATIVE"] = str(root / "missing native binary")
        missing, missing_payload, _ = run(harness, *base, "--backend", "native", env=env)
        check("missing native delegate fails cleanly",
              missing.returncode == 1 and isinstance(missing_payload, dict) and "error" in missing_payload,
              [missing.returncode, missing_payload, missing.stderr])
        rg, rg_payload, _ = run(harness, *base, "--backend", "ripgrep", env=env)
        check("ripgrep does not require native delegate",
              rg.returncode == 0 and canonical_success(rg_payload) and rg_payload["matches"][0]["path"] == "a.txt",
              [rg.returncode, rg_payload, rg.stderr])
        direct, direct_payload, _ = run(native, *base, "--backend", "native", env=env)
        check("direct native ignores delegate override",
              direct.returncode == 0 and canonical_success(direct_payload) and
              direct_payload["matches"][0]["path"] == "a.txt",
              [direct.returncode, direct_payload, direct.stderr])

        relative_env = os.environ.copy()
        relative_env["HARNESS_NATIVE"] = os.path.relpath(native, Path.cwd())
        relative_env.pop("HARNESS_NATIVE_DELEGATING", None)
        relative, relative_payload, _ = run(harness, *base, "--backend", "native", env=relative_env)
        check("relative delegate path uses the preflighted file",
              relative.returncode == 0 and canonical_success(relative_payload) and
              relative_payload["matches"][0]["path"] == "a.txt",
              [relative.returncode, relative_payload, relative.stderr, relative_env["HARNESS_NATIVE"]])

        marker = root / "delegate-called"
        stub = root / "delegate-stub"
        stub.write_text("#!/bin/sh\nprintf called > \"$HARNESS_STUB_MARKER\"\nprintf '%s\\n' '{\"matches\":[],\"truncated\":false}'\n")
        stub.chmod(0o755)
        stub_env = os.environ.copy()
        stub_env["HARNESS_NATIVE"] = str(stub)
        stub_env["HARNESS_STUB_MARKER"] = str(marker)
        stub_env["HARNESS_NATIVE_DELEGATING"] = "0"
        valid, valid_payload, _ = run(harness, *base, "--backend", "native", env=stub_env)
        check("valid request reaches the delegate with marker zero",
              valid.returncode == 0 and canonical_success(valid_payload) and marker.exists(),
              [valid.returncode, valid_payload, valid.stderr, marker.exists()])

        equals = root / "delegate=stub"
        equals.write_bytes(stub.read_bytes())
        equals.chmod(0o755)
        equals_env = dict(stub_env, HARNESS_NATIVE=str(equals))
        marker.unlink(missing_ok=True)
        equal_result, equal_payload, _ = run(harness, *base, "--backend", "native", env=equals_env)
        check("native delegate path containing equals is refused before spawn",
              equal_result.returncode == 2 and not marker.exists() and isinstance(equal_payload, dict) and "error" in equal_payload,
              [equal_result.returncode, equal_payload, equal_result.stderr, marker.exists()])

        validation_cases = [
            ("permission", ["search", "--workspace", str(root), "--pattern", "foo", "--backend", "native", "--json"], 3),
            ("zero limit", [*base, "--backend", "native", "--limit", "0"], 2),
            ("excessive limit", [*base, "--backend", "native", "--limit", "513"], 2),
            ("zero timeout", [*base, "--backend", "native", "--timeout-ms", "0"], 2),
            ("missing workspace", ["search", "--workspace", str(root / "missing"), "--pattern", "foo",
                                    "--backend", "native", "--yes", "--json"], 1),
        ]
        for name, command, expected_code in validation_cases:
            marker.unlink(missing_ok=True)
            completed, payload, _ = run(harness, *command, env=stub_env)
            check(f"delegate validation precedes spawn: {name}",
                  completed.returncode == expected_code and not marker.exists() and
                  isinstance(payload, dict) and "error" in payload and "matches" not in payload,
                  [completed.returncode, payload, completed.stderr, marker.exists()])

        sleeping = root / "sleeping-delegate"
        sleeping.write_text("#!/bin/sh\nprintf started > \"$HARNESS_STUB_MARKER\"\nexec sleep 5\n")
        sleeping.chmod(0o755)
        sleep_env = os.environ.copy()
        sleep_env["HARNESS_NATIVE"] = str(sleeping)
        sleep_env["HARNESS_STUB_MARKER"] = str(marker)
        marker.unlink(missing_ok=True)
        timed, timed_payload, wall_ns = run(harness, *base, "--backend", "native", "--timeout-ms", "100", env=sleep_env)
        check("delegate timeout is end-to-end",
              timed.returncode == 4 and marker.exists() and wall_ns < 3_000_000_000 and
              isinstance(timed_payload, dict) and "error" in timed_payload,
              [timed.returncode, timed_payload, timed.stderr, wall_ns, marker.exists()])

        oversized = root / "oversized-delegate"
        oversized.write_text("#!/bin/sh\nhead -c 1048577 /dev/zero | tr '\\000' x\n")
        oversized.chmod(0o755)
        oversized_env = os.environ.copy()
        oversized_env["HARNESS_NATIVE"] = str(oversized)
        large, large_payload, _ = run(harness, *base, "--backend", "native", env=oversized_env)
        check("delegate stdout obeys the public output bound",
              large.returncode == 2 and isinstance(large_payload, dict) and "error" in large_payload,
              [large.returncode, large_payload, large.stderr])

        nonexecutable = root / "nonexecutable-delegate"
        nonexecutable.write_text("#!/bin/sh\nprintf '%s\\n' '{\"matches\":[],\"truncated\":false}'\n")
        nonexecutable.chmod(0o644)
        nonexecutable_env = os.environ.copy()
        nonexecutable_env["HARNESS_NATIVE"] = str(nonexecutable)
        denied, denied_payload, _ = run(harness, *base, "--backend", "native", env=nonexecutable_env)
        check("non-executable delegate is an operational error",
              denied.returncode == 2 and isinstance(denied_payload, dict) and "error" in denied_payload,
              [denied.returncode, denied_payload, denied.stderr])

        false_truncation = root / "false-truncation-delegate"
        false_truncation.write_text("#!/bin/sh\nprintf '%s\\n' '{\"matches\":[],\"truncated\":true}'\n")
        false_truncation.chmod(0o755)
        truncation_env = os.environ.copy()
        truncation_env["HARNESS_NATIVE"] = str(false_truncation)
        truncated, truncated_payload, _ = run(harness, *base, "--backend", "native", env=truncation_env)
        check("delegate truncation invariant is validated",
              truncated.returncode == 2 and isinstance(truncated_payload, dict) and "error" in truncated_payload,
              [truncated.returncode, truncated_payload, truncated.stderr])

        oversized_stderr = root / "oversized-stderr-delegate"
        oversized_stderr.write_text("#!/bin/sh\nprintf '%s\\n' '{\"matches\":[],\"truncated\":false}'\nhead -c 1048577 /dev/zero | tr '\\000' x >&2\n")
        oversized_stderr.chmod(0o755)
        stderr_env = os.environ.copy()
        stderr_env["HARNESS_NATIVE"] = str(oversized_stderr)
        large_stderr, stderr_payload, _ = run(harness, *base, "--backend", "native", env=stderr_env)
        check("delegate stderr is bounded",
              large_stderr.returncode == 2 and isinstance(stderr_payload, dict) and "error" in stderr_payload,
              [large_stderr.returncode, stderr_payload, len(large_stderr.stderr)])

        garbage = root / "garbage-delegate"
        garbage.write_text("#!/bin/sh\nprintf 'not-json\\n'\n")
        garbage.chmod(0o755)
        garbage_env = os.environ.copy()
        garbage_env["HARNESS_NATIVE"] = str(garbage)
        invalid, invalid_payload, _ = run(harness, *base, "--backend", "native", env=garbage_env)
        check("successful delegate output is validated before forwarding",
              invalid.returncode == 2 and invalid.stdout != "not-json\n" and
              isinstance(invalid_payload, dict) and "error" in invalid_payload,
              [invalid.returncode, invalid_payload, invalid.stderr])

        recursion_env = os.environ.copy()
        recursion_env["HARNESS_NATIVE"] = str(harness)
        recursion_env.pop("HARNESS_NATIVE_DELEGATING", None)
        recursive, recursive_payload, recursive_wall_ns = run(
            harness, *base, "--backend", "native", "--timeout-ms", "1000", env=recursion_env)
        check("self-delegation is refused without a process chain",
              recursive.returncode == 2 and recursive_wall_ns < 2_000_000_000 and
              isinstance(recursive_payload, dict) and "error" in recursive_payload,
              [recursive.returncode, recursive_payload, recursive.stderr, recursive_wall_ns])

    report = {"harness": str(harness), "native": str(native), "checks": checks,
              "ok": all(item["ok"] for item in checks)}
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    print(f"{sum(item['ok'] for item in checks)}/{len(checks)} modular checks passed")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
