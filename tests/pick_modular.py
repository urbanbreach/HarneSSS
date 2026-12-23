#!/usr/bin/env python3
"""Modular reachability and hostile-delegate checks for pick backends."""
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


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("harness", type=Path)
    parser.add_argument("dispatcher", type=Path)
    parser.add_argument("fzf", type=Path)
    parser.add_argument("--native-root", type=Path, default=Path("./harness-native"))
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    harness, dispatcher, fzf = args.harness.resolve(), args.dispatcher.resolve(), args.fzf.resolve()
    native_root = args.native_root.resolve()
    checks = []

    def run(binary, *arguments, env=None, timeout=20, cwd=None):
        started = time.perf_counter_ns()
        completed = subprocess.run([str(binary), *map(str, arguments)], capture_output=True,
                                   env=env, timeout=timeout, cwd=cwd)
        wall = time.perf_counter_ns() - started
        try:
            payload = json.loads(completed.stdout) if completed.stdout else None
        except (UnicodeDecodeError, json.JSONDecodeError):
            payload = {"invalid_stdout": completed.stdout.decode("utf-8", errors="replace")}
        return completed, payload, wall

    def check(name, condition, detail):
        checks.append({"name": name, "ok": bool(condition), "detail": detail})
        print(f"{'ok' if condition else 'FAIL'}: {name}")

    def clean_env():
        env = os.environ.copy()
        for key in ("HARNESS_PICK_NATIVE", "HARNESS_PICK_FZF", "HARNESS_PICK_DELEGATING",
                    "HARNESS_PICK_CORE", "HARNESS_PICK_DEADLINE_NS", "HARNESS_PICK_SNAPSHOT_STDIN",
                    "HARNESS_STUB_MARKER", "HARNESS_TEST_SECRET"):
            env.pop(key, None)
        return env

    for command in (("--version",), ("--help",), ("status", "--json")):
        core, _, _ = run(harness, *command, env=clean_env())
        direct, _, _ = run(native_root, *command, env=clean_env())
        check(f"non-pick identity {' '.join(command)}",
              (core.returncode, core.stdout, core.stderr) == (direct.returncode, direct.stdout, direct.stderr),
              {"core": [core.returncode, core.stdout.decode(), core.stderr.decode()],
               "native": [direct.returncode, direct.stdout.decode(), direct.stderr.decode()]})

    with tempfile.TemporaryDirectory(prefix="harness modular pick ") as temporary:
        root = Path(temporary)
        workspace = root / "workspace with spaces"
        workspace.mkdir()
        (workspace / "items").write_bytes(b"alpha\0beta\0alphabet\0")
        (root / "outside").write_bytes(b"outside\0")
        marker = root / "delegate-called"
        good_output = '{"items":[{"index":0,"text":"alpha"},{"index":2,"text":"alphabet"}],"truncated":false}'
        good_payload = json.loads(good_output)

        def base(backend, *extra, core=True):
            command = ["pick"] if core else []
            command += ["--workspace", workspace, "--file", "items", "--query", "ap", "--backend", backend,
                        "--yes", "--json", *extra]
            return command

        def stub(name, body, mode=0o755):
            path = root / name
            path.write_text("#!/bin/sh\n" + body)
            path.chmod(mode)
            return path

        def called(body):
            return f"printf called > {shlex.quote(str(marker))}\n" + body

        def good_stub(name):
            return stub(name, called(f"printf '%s\\n' {shlex.quote(good_output)}\n"))

        def override_env(backend, path):
            env = clean_env()
            env["HARNESS_PICK_NATIVE" if backend == "native" else "HARNESS_PICK_FZF"] = str(path)
            return env

        isolated = root / "core only"
        isolated.mkdir()
        core_only = isolated / "harness"
        shutil.copy2(harness, core_only)
        missing_dispatcher, payload, _ = run(core_only, *base("native"), env=clean_env())
        check("missing fixed dispatcher fails cleanly",
              missing_dispatcher.returncode == 1 and isinstance(payload, dict) and "error" in payload,
              [missing_dispatcher.returncode, payload, missing_dispatcher.stderr.decode()])

        value_args = ["--workspace", workspace, "--file", "--json", "--yes"]
        core_value, _, _ = run(core_only, "pick", *value_args, env=clean_env())
        direct_value, _, _ = run(dispatcher, *value_args, env=clean_env())
        check("file value shaped like --json stays plain across layers",
              (core_value.returncode, core_value.stdout, core_value.stderr) ==
              (direct_value.returncode, direct_value.stdout, direct_value.stderr) ==
              (1, b"", b"I/O error\n"),
              [core_value.returncode, core_value.stdout.decode(), core_value.stderr.decode(),
               direct_value.returncode, direct_value.stdout.decode(), direct_value.stderr.decode()])

        core_usage, _, _ = run(core_only, "pick", "--query", "--json", env=clean_env())
        direct_usage, _, _ = run(dispatcher, "--query", "--json", env=clean_env())
        check("query value shaped like --json does not select an envelope",
              core_usage.returncode == 1 and direct_usage.returncode == 2 and
              core_usage.stdout == direct_usage.stdout == b"" and
              b"\"error\"" not in core_usage.stderr + direct_usage.stderr,
              [core_usage.returncode, core_usage.stderr.decode(), direct_usage.returncode, direct_usage.stderr.decode()])

        for backend in ("native", "fzf"):
            direct_binary = dispatcher if backend == "native" else fzf
            core_result, core_payload, _ = run(harness, *base(backend), env=clean_env())
            direct_result, direct_payload, _ = run(direct_binary, *base(backend, core=False), env=clean_env())
            check(f"core and direct {backend} identity",
                  (core_result.returncode, core_result.stdout, core_result.stderr) ==
                  (direct_result.returncode, direct_result.stdout, direct_result.stderr) and core_payload == good_payload,
                  [core_result.returncode, core_payload, direct_result.returncode, direct_payload])

            missing_env = override_env(backend, root / f"missing {backend} helper")
            missing, payload, _ = run(harness, *base(backend), env=missing_env)
            check(f"missing {backend} delegate fails cleanly",
                  missing.returncode == 1 and isinstance(payload, dict) and "error" in payload,
                  [missing.returncode, payload, missing.stderr.decode()])

            good = good_stub(f"good {backend} helper")
            relative_env = override_env(backend, os.path.relpath(good, Path.cwd()))
            marker.unlink(missing_ok=True)
            relative, payload, _ = run(harness, *base(backend), env=relative_env)
            check(f"relative {backend} override uses preflighted file",
                  relative.returncode == 0 and payload == good_payload and marker.exists(),
                  [relative.returncode, payload, relative.stderr.decode(), marker.exists()])

            spaced = root / f"helper with spaces {backend}"
            shutil.copy2(good, spaced)
            marker.unlink(missing_ok=True)
            spaced_result, payload, _ = run(harness, *base(backend), env=override_env(backend, spaced))
            check(f"{backend} override path containing spaces",
                  spaced_result.returncode == 0 and payload == good_payload and marker.exists(),
                  [spaced_result.returncode, payload, spaced_result.stderr.decode(), marker.exists()])

            equals = stub(f"real={backend}-helper", called(f"printf '%s\\n' {shlex.quote(good_output)}\n"))
            marker.unlink(missing_ok=True)
            equals_result, payload, _ = run(harness, *base(backend), env=override_env(backend, equals))
            check(f"{backend} resolved path containing equals is refused before spawn",
                  equals_result.returncode == 2 and not marker.exists() and isinstance(payload, dict) and "error" in payload,
                  [equals_result.returncode, payload, equals_result.stderr.decode(), marker.exists()])

            for marker_value, expected_ok in (("0", True), ("true", True), ("1", False)):
                marker.unlink(missing_ok=True)
                env = override_env(backend, good)
                env["HARNESS_PICK_DELEGATING"] = marker_value
                result, payload, _ = run(harness, *base(backend), env=env)
                check(f"{backend} delegation marker {marker_value!r}",
                      (result.returncode == 0 and marker.exists()) if expected_ok else
                      (result.returncode == 2 and not marker.exists() and isinstance(payload, dict) and "error" in payload),
                      [result.returncode, payload, result.stderr.decode(), marker.exists()])

            recursive = stub(f"recursive-{backend}", f"exec {shlex.quote(str(harness))} pick \"$@\"\n")
            marker.unlink(missing_ok=True)
            recursive_result, payload, wall = run(harness, *base(backend, "--timeout-ms", "1000"),
                                                   env=override_env(backend, recursive))
            check(f"{backend} self-delegation is refused without a process chain",
                  recursive_result.returncode == 2 and wall < 2_000_000_000 and isinstance(payload, dict) and "error" in payload,
                  [recursive_result.returncode, payload, recursive_result.stderr.decode(), wall])

            validation_cases = [
                ("permission", ["pick", "--workspace", workspace, "--file", "items", "--query", "ap", "--backend", backend, "--json"], 3),
                ("invalid limit", base(backend, "--limit", "0"), 2),
                ("zero timeout", base(backend, "--timeout-ms", "0"), 2),
                ("outside", ["pick", "--workspace", workspace, "--file", "../outside", "--query", "ap", "--backend", backend, "--yes", "--json"], 3),
            ]
            for name, command, expected in validation_cases:
                marker.unlink(missing_ok=True)
                result, payload, _ = run(harness, *command, env=override_env(backend, good))
                check(f"{backend} validation precedes spawn: {name}",
                      result.returncode == expected and not marker.exists() and isinstance(payload, dict) and "error" in payload,
                      [result.returncode, payload, result.stderr.decode(), marker.exists()])

            pidfile = root / f"sleeping-{backend}.pid"
            sleeping = stub(f"sleeping-{backend}", called(f"printf '%s\\n' \"$$\" > {shlex.quote(str(pidfile))}\nexec sleep 5\n"))
            marker.unlink(missing_ok=True)
            pidfile.unlink(missing_ok=True)
            timed, payload, wall = run(harness, *base(backend, "--timeout-ms", "100"),
                                       env=override_env(backend, sleeping))
            delegate_state = "missing-pid"
            if pidfile.exists():
                delegate_pid = int(pidfile.read_text().strip())
                deadline = time.monotonic() + 2.0
                while time.monotonic() < deadline:
                    try:
                        delegate_state = Path(f"/proc/{delegate_pid}/stat").read_text().split()[2]
                    except FileNotFoundError:
                        delegate_state = "gone"
                        break
                    if delegate_state == "Z":
                        break
                    time.sleep(0.01)
            check(f"{backend} delegate timeout is end-to-end and reaps the child",
                  timed.returncode == 4 and wall < 3_000_000_000 and marker.exists() and delegate_state == "gone"
                  and isinstance(payload, dict) and "error" in payload,
                  [timed.returncode, payload, timed.stderr.decode(), wall, marker.exists(), delegate_state])

            nonexecutable = stub(f"nonexecutable-{backend}", f"printf '%s\\n' {shlex.quote(good_output)}\n", 0o644)
            denied, payload, _ = run(harness, *base(backend), env=override_env(backend, nonexecutable))
            check(f"{backend} non-executable delegate is rejected",
                  denied.returncode == 2 and isinstance(payload, dict) and "error" in payload,
                  [denied.returncode, payload, denied.stderr.decode()])
            directory, payload, _ = run(harness, *base(backend), env=override_env(backend, root))
            check(f"{backend} directory delegate is rejected",
                  directory.returncode == 2 and isinstance(payload, dict) and "error" in payload,
                  [directory.returncode, payload, directory.stderr.decode()])

            hostile = [
                ("garbage", "printf 'not-json\\n'\n"),
                ("unsorted", "printf '%s\\n' '{\"items\":[{\"index\":2,\"text\":\"alphabet\"},{\"index\":0,\"text\":\"alpha\"}],\"truncated\":false}'\n"),
                ("duplicate indices", "printf '%s\\n' '{\"items\":[{\"index\":0,\"text\":\"alpha\"},{\"index\":0,\"text\":\"alpha\"}],\"truncated\":false}'\n"),
                ("wrong text", "printf '%s\\n' '{\"items\":[{\"index\":0,\"text\":\"fake\"}],\"truncated\":false}'\n"),
                ("out of range", "printf '%s\\n' '{\"items\":[{\"index\":99,\"text\":\"alpha\"}],\"truncated\":false}'\n"),
                ("false truncation", "printf '%s\\n' '{\"items\":[],\"truncated\":true}'\n"),
                ("noncanonical", "printf '%s\\n' '{\"items\": [],\"truncated\":false}'\n"),
                ("multiple values", "printf '%s\\n%s\\n' '{}' '{}'\n"),
                ("oversized stdout", "head -c 1048577 /dev/zero | tr '\\000' x\n"),
                ("stderr on success", f"printf '%s\\n' {shlex.quote(good_output)}\nprintf bad >&2\n"),
                ("oversized stderr", f"printf '%s\\n' {shlex.quote(good_output)}\nhead -c 1048577 /dev/zero | tr '\\000' x >&2\n"),
                ("nonzero fake success", f"printf '%s\\n' {shlex.quote(good_output)}\nprintf secret >&2\nexit 7\n"),
            ]
            for name, body in hostile:
                path = stub(f"hostile-{backend}-{name.replace(' ', '-')}", body)
                result, payload, _ = run(harness, *base(backend), env=override_env(backend, path))
                expected_code = 1 if name == "nonzero fake success" else 2
                check(f"{backend} hostile delegate: {name}",
                      result.returncode == expected_code and isinstance(payload, dict) and "error" in payload and
                      (name != "garbage" or result.stdout != b"not-json\n"),
                      [result.returncode, payload, result.stderr.decode()[:300], len(result.stdout)])

            for status in (1, 2, 3, 4, 7):
                category = status if status in (2, 3, 4) else 1
                failing = stub(f"status-{backend}-{status}",
                    f"printf '%s\\n' {shlex.quote(good_output)}\nprintf secret >&2\nexit {status}\n")
                env = override_env(backend, failing)
                core_result, core_payload, _ = run(harness, *base(backend), env=env)
                direct_result, direct_payload, _ = run(dispatcher, *base(backend, core=False), env=env)
                check(f"{backend} nonzero status {status} preserves category without streams",
                      core_result.returncode == category and direct_result.returncode == category and
                      core_result.stdout == direct_result.stdout and core_payload == direct_payload and
                      isinstance(core_payload, dict) and "error" in core_payload and
                      b"secret" not in core_result.stdout + core_result.stderr and
                      core_result.stdout != (good_output + "\n").encode(),
                      [core_result.returncode, direct_result.returncode, core_payload, direct_payload,
                       core_result.stderr.decode()[:200], direct_result.stderr.decode()[:200]])

            secret = "pick-secret-do-not-leak"
            leaking = stub(f"secret-{backend}", f"printf '%s' {shlex.quote(secret)} >&2\nprintf '%s\\n' {shlex.quote(good_output)}\nexit 7\n")
            env = override_env(backend, leaking)
            env["HARNESS_TEST_SECRET"] = secret
            result, payload, _ = run(harness, *base(backend), env=env)
            check(f"{backend} delegate diagnostics do not leak secrets",
                  secret.encode() not in result.stdout + result.stderr and result.returncode == 1 and
                  result.stdout != (good_output + "\n").encode(),
                  [result.returncode, payload, result.stderr.decode()[:300]])

            environment_marker = root / f"environment-{backend}"
            environment_probe = stub(f"environment-{backend}",
                f"printf '%s' \"${{HARNESS_TEST_SECRET:-unset}}\" > {shlex.quote(str(environment_marker))}\n"
                f"printf '%s\\n' {shlex.quote(good_output)}\n")
            env = override_env(backend, environment_probe)
            env["HARNESS_TEST_SECRET"] = secret
            result, _, _ = run(harness, *base(backend), env=env)
            check(f"{backend} secret is absent from delegate environment",
                  result.returncode == 0 and environment_marker.read_text() == "unset",
                  [result.returncode, environment_marker.read_text() if environment_marker.exists() else "missing"])

        # The dispatcher must send the exact snapshot it validated. Changing the
        # pathname after the wrapper starts must not change the leaf's input.
        generation_started = root / "generation-started"
        generation_release = root / "generation-release"
        generation_wrapper = stub("fzf-generation-wrapper",
            f"printf started > {shlex.quote(str(generation_started))}\n"
            f"while [ ! -f {shlex.quote(str(generation_release))} ]; do sleep 0.01; done\n"
            f"exec {shlex.quote(str(fzf))} \"$@\"\n")
        items = workspace / "items"
        items.write_bytes(b"original\0")
        generation_command = ["pick", "--workspace", workspace, "--file", "items", "--query", "original",
                              "--backend", "fzf", "--yes", "--json"]
        process = subprocess.Popen([str(harness), *map(str, generation_command)], stdout=subprocess.PIPE,
                                   stderr=subprocess.PIPE, env=override_env("fzf", generation_wrapper))
        generation_detail = "wrapper-not-started"
        try:
            wait_until = time.monotonic() + 2.0
            while not generation_started.exists() and time.monotonic() < wait_until:
                time.sleep(0.01)
            if generation_started.exists():
                items.write_bytes(b"replacement\0")
                generation_release.touch()
            stdout, stderr = process.communicate(timeout=20)
            try:
                generation_payload = json.loads(stdout) if stdout else None
            except (UnicodeDecodeError, json.JSONDecodeError):
                generation_payload = {"invalid_stdout": stdout.decode("utf-8", errors="replace")}
            expected_generation = {"items": [{"index": 0, "text": "original"}], "truncated": False}
            generation_detail = [process.returncode, generation_payload, stderr.decode()[:300]]
            check("delegated leaf uses the dispatcher's immutable stdin snapshot",
                  generation_started.exists() and process.returncode == 0 and generation_payload == expected_generation,
                  generation_detail)
        finally:
            if process.poll() is None:
                process.kill()
                process.communicate()
            items.write_bytes(b"alpha\0beta\0alphabet\0")

        direct_fzf, payload, _ = run(fzf, *base("fzf", core=False), env=override_env("fzf", root / "missing"))
        check("direct fzf helper ignores dispatcher override",
              direct_fzf.returncode == 0 and payload == good_payload,
              [direct_fzf.returncode, payload, direct_fzf.stderr.decode()])
        wrong, payload, _ = run(fzf, *base("native", core=False), env=clean_env())
        check("direct fzf helper refuses native backend",
              wrong.returncode == 2 and isinstance(payload, dict) and "error" in payload,
              [wrong.returncode, payload, wrong.stderr.decode()])

        bin_dir = root / "bin with spaces"
        bin_dir.mkdir()
        for source, name in ((harness, "harness"), (dispatcher, "harness-pick"), (fzf, "harness-pick-fzf")):
            shutil.copy2(source, bin_dir / name)
        for backend in ("native", "fzf"):
            result, payload, _ = run(bin_dir / "harness", *base(backend), env=clean_env())
            check(f"binary directory containing spaces: {backend}",
                  result.returncode == 0 and payload == good_payload,
                  [result.returncode, payload, result.stderr.decode()])

    report = {"harness": str(harness), "dispatcher": str(dispatcher), "fzf": str(fzf),
              "checks": checks, "passed": sum(check["ok"] for check in checks),
              "total": len(checks), "ok": all(check["ok"] for check in checks)}
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    print(f"{report['passed']}/{report['total']} modular pick checks passed")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
