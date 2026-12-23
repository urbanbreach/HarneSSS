#!/usr/bin/env python3
"""Fixed-sibling reachability and fail-closed checks for structured diff."""
import argparse
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
import diff_conformance as contract


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("harness", type=Path)
    parser.add_argument("diff", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    harness, diff = args.harness.resolve(), args.diff.resolve()
    checks = []
    command_count = 0

    def run(binary, arguments, env=None, timeout=20, cwd=None):
        nonlocal command_count
        command_count += 1
        started = time.perf_counter_ns()
        completed = subprocess.run([str(binary), *map(str, arguments)], capture_output=True,
                                   env=env or contract.clean_env(), timeout=timeout, cwd=cwd)
        wall = time.perf_counter_ns() - started
        return completed, wall

    def check(name, condition, detail):
        checks.append({"name": name, "ok": bool(condition), "detail": detail})
        print(f"{'ok' if condition else 'FAIL'}: {name}")

    def detail(completed, wall=None):
        value = {"code": completed.returncode,
                 "stdout": completed.stdout.decode("utf-8", errors="replace")[:500],
                 "stderr": completed.stderr.decode("utf-8", errors="replace")[:500]}
        if wall is not None:
            value["wall_ns"] = wall
        return value

    def envelope(code):
        return (json.dumps({"error": {"kind": contract.MESSAGES[code]}}, separators=(",", ":")) + "\n").encode()

    with tempfile.TemporaryDirectory(prefix="harness modular diff ") as temporary:
        root = Path(temporary)
        workspace = root / "workspace with spaces"
        workspace.mkdir()
        (workspace / "old file").write_bytes(b"a\nb\n")
        (workspace / "new file").write_bytes(b"a\nx\nb\n")
        expected = contract.expected(b"a\nb\n", b"a\nx\nb\n")
        marker = root / "marker"

        def base(backend, core=True, old="old file", new="new file", extra=(), permitted=True, json_flag=True):
            command = ["diff"] if core else []
            command += ["--workspace", workspace, "--old", old, "--new", new, "--backend", backend]
            if permitted:
                command.append("--yes")
            if json_flag:
                command.append("--json")
            command += list(extra)
            return command

        for backend in ("native", "git"):
            core, _ = run(harness, base(backend))
            direct, _ = run(diff, base(backend, core=False))
            check(f"core and direct {backend} identity",
                  (core.returncode, core.stdout, core.stderr) == (direct.returncode, direct.stdout, direct.stderr)
                  and core.returncode == 0 and core.stdout == expected and not core.stderr,
                  {"core": detail(core), "direct": detail(direct)})
            for name, arguments, code in (
                ("missing input", base(backend, old="missing"), 1),
                ("permission", base(backend, permitted=False), 3),
                ("invalid timeout", base(backend, extra=("--timeout-ms", "0")), 2),
                ("invalid backend", base(backend, extra=("--backend", "bad")), 2),
            ):
                core, _ = run(harness, arguments)
                direct_arguments = arguments[1:] if arguments[0] == "diff" else arguments
                direct, _ = run(diff, direct_arguments)
                check(f"{backend} error identity: {name}",
                      (core.returncode, core.stdout, core.stderr) == (direct.returncode, direct.stdout, direct.stderr)
                      and core.returncode == code and core.stdout == envelope(code),
                      {"core": detail(core), "direct": detail(direct)})

        isolated = root / "core only"
        isolated.mkdir()
        core_only = isolated / "harness"
        shutil.copy2(harness, core_only)
        shutil.copy2(harness.parent / "harness-manager", core_only.parent / "harness-manager")
        missing, _ = run(core_only, base("native"))
        check("missing fixed sibling fails closed",
              missing.returncode == 1 and missing.stdout == envelope(1) and not missing.stderr,
              detail(missing))
        missing_text, _ = run(core_only, base("native", json_flag=False))
        check("missing fixed sibling non-json error",
              missing_text.returncode == 1 and not missing_text.stdout and missing_text.stderr == b"I/O error\n",
              detail(missing_text))
        value_args = ["diff", "--workspace", workspace, "--old", "--json", "--new", "new file",
                      "--backend", "native", "--yes"]
        value_result, _ = run(core_only, value_args)
        check("option value shaped like --json does not select an envelope",
              value_result.returncode == 1 and not value_result.stdout and value_result.stderr == b"I/O error\n",
              detail(value_result))

        bin_dir = root / "bin with spaces = ready"
        bin_dir.mkdir()
        shutil.copy2(harness, bin_dir / "harness")
        shutil.copy2(harness.parent / "harness-manager", bin_dir / "harness-manager")
        shutil.copy2(diff, bin_dir / "harness-diff")
        for backend in ("native", "git"):
            spaced, _ = run(bin_dir / "harness", base(backend))
            check(f"binary and input paths containing spaces/equals: {backend}",
                  spaced.returncode == 0 and spaced.stdout == expected and not spaced.stderr,
                  detail(spaced))

        def stub(name, body, mode=0o755):
            path = root / name
            path.write_text("#!/bin/sh\n" + body)
            path.chmod(mode)
            return path

        hostile = stub("hostile override", f"printf called > {shlex.quote(str(marker))}\nexit 9\n")
        for backend in ("native", "git"):
            env = contract.clean_env()
            for key in ("HARNESS_DIFF", "HARNESS_DIFF_NATIVE", "HARNESS_DIFF_GIT"):
                env[key] = str(hostile)
            env["HARNESS_DIFF_DELEGATING"] = "1"
            env["HARNESS_DIFF_CORE"] = "1"
            marker.unlink(missing_ok=True)
            result, _ = run(harness, base(backend), env=env)
            check(f"arbitrary override environment is ignored: {backend}",
                  result.returncode == 0 and result.stdout == expected and not marker.exists(), detail(result))

        def isolated_sibling(name, body=None, mode=0o755, directory=False, copy_core=False):
            folder = root / name
            folder.mkdir()
            shutil.copy2(harness, folder / "harness")
            shutil.copy2(harness.parent / "harness-manager", folder / "harness-manager")
            sibling = folder / "harness-diff"
            if directory:
                sibling.mkdir()
            elif copy_core:
                shutil.copy2(harness, sibling)
            else:
                sibling.write_text("#!/bin/sh\n" + body)
                sibling.chmod(mode)
            return folder / "harness"

        nonexec_marker = root / "nonexec-called"
        nonexec = isolated_sibling("nonexecutable sibling",
                                   f"printf called > {shlex.quote(str(nonexec_marker))}\n", mode=0o644)
        result, _ = run(nonexec, base("native"))
        check("nonexecutable sibling is rejected before spawn",
              result.returncode == 2 and result.stdout == envelope(2) and not nonexec_marker.exists(), detail(result))
        mode_zero_marker = root / "mode-zero-called"
        mode_zero = isolated_sibling("mode zero sibling",
                                     f"printf called > {shlex.quote(str(mode_zero_marker))}\n", mode=0)
        result, _ = run(mode_zero, base("native"))
        check("mode-zero sibling is rejected before spawn",
              result.returncode == 2 and result.stdout == envelope(2) and not mode_zero_marker.exists(), detail(result))
        directory = isolated_sibling("directory sibling", directory=True)
        result, _ = run(directory, base("native"))
        check("directory sibling is rejected", result.returncode == 2 and result.stdout == envelope(2), detail(result))
        recursive = isolated_sibling("recursive sibling", copy_core=True)
        result, wall = run(recursive, base("native", extra=("--timeout-ms", "1000")))
        check("core copy cannot recurse through fixed sibling",
              result.returncode == 2 and result.stdout == envelope(2) and wall < 2_000_000_000,
              detail(result, wall))

        extra_root = '{"operations":[],"old_final_newline":false,"new_final_newline":false,"extra":0}'
        trailing_junk = expected.decode().strip() + "junk}"
        extra_operation = '{"operations":[{"op":"=","count":1,"extra":0}],"old_final_newline":false,"new_final_newline":false}'
        noncanonical_count = '{"operations":[{"op":"=","count":01}],"old_final_newline":false,"new_final_newline":false}'
        unpaired_surrogate = '{"operations":[{"op":"+","text":"\\ud800"}],"old_final_newline":false,"new_final_newline":false}'
        hostile_success = [
            ("garbage", "printf 'not-json\\n'\n"),
            ("wrong shape", "printf '%s\\n' '{}\n'\n"),
            ("extra root field", f"printf '%s\\n' '{extra_root}'\n"),
            ("trailing junk", f"printf '%s\\n' '{trailing_junk}'\n"),
            ("extra operation field", f"printf '%s\\n' '{extra_operation}'\n"),
            ("noncanonical count", f"printf '%s\\n' '{noncanonical_count}'\n"),
            ("unpaired surrogate", f"printf '%s\\n' '{unpaired_surrogate}'\n"),
            ("stderr on success", f"printf '%s\\n' '{expected.decode().strip()}'\nprintf secret >&2\n"),
            ("oversized stdout", "head -c 1048577 /dev/zero | tr '\\000' x\n"),
        ]
        for name, body in hostile_success:
            binary = isolated_sibling(f"hostile success {name}", body)
            result, _ = run(binary, base("native"))
            check(f"hostile successful sibling: {name}",
                  result.returncode == 2 and result.stdout == envelope(2) and b"secret" not in result.stdout + result.stderr
                  and result.stdout != b"not-json\n", detail(result))

        for status in (1, 2, 3, 4, 7):
            body = f"printf '%s\\n' '{expected.decode().strip()}'\nprintf secret >&2\nexit {status}\n"
            binary = isolated_sibling(f"status sibling {status}", body)
            result, _ = run(binary, base("native"))
            category = status if status in (2, 3, 4) else 1
            check(f"nonzero sibling status {status} is normalized and suppressed",
                  result.returncode == category and result.stdout == envelope(category)
                  and b"secret" not in result.stdout + result.stderr and result.stdout != expected,
                  detail(result))

        environment_marker = root / "environment"
        environment_body = (
            f"printf '%s\\n' \"${{HARNESS_TEST_SECRET:-unset}}\" > {shlex.quote(str(environment_marker))}\n"
            f"printf '%s\\n' \"${{HARNESS_DIFF_CORE:-unset}}\" >> {shlex.quote(str(environment_marker))}\n"
            f"exec {shlex.quote(str(diff))} \"$@\"\n"
        )
        environment_binary = isolated_sibling("environment sibling", environment_body)
        env = contract.clean_env()
        env["HARNESS_TEST_SECRET"] = "diff-secret-do-not-leak"
        env["HARNESS_DIFF_CORE"] = "1"
        result, _ = run(environment_binary, base("git"), env=env)
        check("fixed sibling receives a scrubbed environment",
              result.returncode == 0 and result.stdout == expected and environment_marker.read_text() == "unset\nunset\n"
              and b"diff-secret-do-not-leak" not in result.stdout + result.stderr,
              {"result": detail(result), "environment": environment_marker.read_text() if environment_marker.exists() else "missing"})

        def scratch_entries():
            return set(Path("/tmp").glob(".harness-diff.blood-tmp-*"))

        before = scratch_entries()
        result, _ = run(diff, base("git", core=False))
        check("git success removes its scratch directory",
              result.returncode == 0 and result.stdout == expected and scratch_entries() == before, detail(result))
        (workspace / "old file").write_bytes(b"")
        (workspace / "new file").write_bytes(b"x" * contract.MAX_INPUT)
        before = scratch_entries()
        result, _ = run(diff, base("git", core=False))
        check("post-git output error also removes scratch",
              result.returncode == 2 and result.stdout == envelope(2) and scratch_entries() == before, detail(result))

    report = {"harness": str(harness), "diff": str(diff), "checks": checks,
              "passed": sum(check["ok"] for check in checks), "total": len(checks),
              "commands": command_count, "ok": all(check["ok"] for check in checks)}
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    print(f"{report['passed']}/{report['total']} modular diff checks passed; {command_count} commands")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
