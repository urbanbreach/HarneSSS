#!/usr/bin/env python3
"""Modular reachability and hostile-delegate checks for file discovery."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("harness", type=Path)
    parser.add_argument("native", type=Path)
    parser.add_argument("fd", type=Path)
    parser.add_argument("--native-root", type=Path, default=Path("./harness-native"))
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    harness = args.harness.resolve()
    helpers = {"native": args.native.resolve(), "fd": args.fd.resolve()}
    native_root = args.native_root.resolve()
    checks = []

    def run(binary, *arguments, env=None, timeout=20):
        started = time.perf_counter_ns()
        completed = subprocess.run([str(binary), *map(str, arguments)], capture_output=True,
                                   env=env, timeout=timeout)
        wall = time.perf_counter_ns() - started
        try:
            payload = json.loads(completed.stdout) if completed.stdout else None
        except json.JSONDecodeError:
            payload = {"invalid_stdout": completed.stdout.decode("utf-8", errors="replace")}
        return completed, payload, wall

    def check(name, condition, detail):
        checks.append({"name": name, "ok": bool(condition), "detail": detail})
        print(f"{'ok' if condition else 'FAIL'}: {name}")

    def clean_env():
        env = os.environ.copy()
        for key in ("HARNESS_FIND_NATIVE", "HARNESS_FIND_FD", "HARNESS_FIND_DELEGATING", "HARNESS_STUB_MARKER"):
            env.pop(key, None)
        return env

    for command in (("--version",), ("--help",), ("status", "--json")):
        core, _, _ = run(harness, *command, env=clean_env())
        direct, _, _ = run(native_root, *command, env=clean_env())
        check(f"non-find identity {' '.join(command)}",
              (core.returncode, core.stdout, core.stderr) == (direct.returncode, direct.stdout, direct.stderr),
              {"core": [core.returncode, core.stdout.decode(), core.stderr.decode()],
               "native": [direct.returncode, direct.stdout.decode(), direct.stderr.decode()]})

    with tempfile.TemporaryDirectory(prefix="harness modular find ") as temporary:
        root = Path(temporary)
        workspace = root / "workspace with spaces"
        workspace.mkdir()
        (workspace / "a.txt").write_text("a")
        marker = root / "delegate-called"

        def base(backend, *extra):
            return ["find", "--workspace", workspace, "--pattern", "", "--backend", backend,
                    "--yes", "--json", *extra]

        def stub(name, body, mode=0o755):
            path = root / name
            path.write_text("#!/bin/sh\n" + body)
            path.chmod(mode)
            return path

        def override_env(backend, path):
            env = clean_env()
            env["HARNESS_FIND_NATIVE" if backend == "native" else "HARNESS_FIND_FD"] = str(path)
            env["HARNESS_STUB_MARKER"] = str(marker)
            return env

        empty = '{"files":[],"truncated":false}'
        for backend, helper in helpers.items():
            missing_env = override_env(backend, root / f"missing {backend} helper")
            missing, payload, _ = run(harness, *base(backend), env=missing_env)
            check(f"missing {backend} delegate fails cleanly",
                  missing.returncode == 1 and isinstance(payload, dict) and "error" in payload,
                  [missing.returncode, payload, missing.stderr.decode()])
            direct, direct_payload, _ = run(helper, "--workspace", workspace, "--pattern", "",
                                            "--backend", backend, "--yes", "--json", env=missing_env)
            check(f"direct {backend} ignores delegate override",
                  direct.returncode == 0 and direct_payload == {"files": [{"path": "a.txt", "kind": "file"}], "truncated": False},
                  [direct.returncode, direct_payload, direct.stderr.decode()])

            relative_env = override_env(backend, os.path.relpath(helper, Path.cwd()))
            relative, relative_payload, _ = run(harness, *base(backend), env=relative_env)
            check(f"relative {backend} override uses preflighted file",
                  relative.returncode == 0 and relative_payload["files"] == [{"path": "a.txt", "kind": "file"}],
                  [relative.returncode, relative_payload, relative.stderr.decode()])

            spaced = root / f"helper with spaces {backend}"
            shutil.copy2(helper, spaced)
            spaced_env = override_env(backend, spaced)
            spaced_result, spaced_payload, _ = run(harness, *base(backend), env=spaced_env)
            check(f"{backend} real override path containing spaces",
                  spaced_result.returncode == 0 and spaced_payload["files"] == [{"path": "a.txt", "kind": "file"}],
                  [spaced_result.returncode, spaced_payload, spaced_result.stderr.decode()])

            equals = stub(f"real={backend}-helper", f"printf called > \"$HARNESS_STUB_MARKER\"\nprintf '%s\\n' '{empty}'\n")
            marker.unlink(missing_ok=True)
            equals_result, equals_payload, _ = run(harness, *base(backend), env=override_env(backend, equals))
            check(f"{backend} real resolved path containing equals is refused before spawn",
                  equals_result.returncode == 2 and not marker.exists() and isinstance(equals_payload, dict) and "error" in equals_payload,
                  [equals_result.returncode, equals_payload, equals_result.stderr.decode(), marker.exists()])

            good = stub(f"good-{backend}", f"printf called > \"$HARNESS_STUB_MARKER\"\nprintf '%s\\n' '{empty}'\n")
            marker.unlink(missing_ok=True)
            zero_env = override_env(backend, good)
            zero_env["HARNESS_FIND_DELEGATING"] = "0"
            zero, zero_payload, _ = run(harness, *base(backend), env=zero_env)
            check(f"{backend} marker zero reaches delegate",
                  zero.returncode == 0 and zero_payload == {"files": [], "truncated": False} and marker.exists(),
                  [zero.returncode, zero_payload, zero.stderr.decode(), marker.exists()])
            marker.unlink(missing_ok=True)
            one_env = override_env(backend, good)
            one_env["HARNESS_FIND_DELEGATING"] = "1"
            one, one_payload, _ = run(harness, *base(backend), env=one_env)
            check(f"{backend} exact marker one refuses before spawn",
                  one.returncode == 2 and not marker.exists() and isinstance(one_payload, dict) and "error" in one_payload,
                  [one.returncode, one_payload, one.stderr.decode(), marker.exists()])
            marker.unlink(missing_ok=True)
            other_env = override_env(backend, good)
            other_env["HARNESS_FIND_DELEGATING"] = "true"
            other, _, _ = run(harness, *base(backend), env=other_env)
            check(f"{backend} non-exact marker is not confused with one",
                  other.returncode == 0 and marker.exists(), [other.returncode, marker.exists()])

            recursive_stub = stub(f"recursive-{backend}", f"exec '{harness}' find \"$@\"\n")
            recursion_env = override_env(backend, recursive_stub)
            recursive, recursive_payload, wall = run(harness, *base(backend, "--timeout-ms", "1000"), env=recursion_env)
            check(f"{backend} self-delegation is refused without a process chain",
                  recursive.returncode == 2 and wall < 2_000_000_000 and isinstance(recursive_payload, dict) and "error" in recursive_payload,
                  [recursive.returncode, recursive_payload, recursive.stderr.decode(), wall])

            marker.unlink(missing_ok=True)
            validation_cases = [
                ("permission", ["find", "--workspace", workspace, "--pattern", "", "--backend", backend, "--json"], 3),
                ("zero limit", base(backend, "--limit", "0"), 2),
                ("excess limit", base(backend, "--limit", "513"), 2),
                ("zero timeout", base(backend, "--timeout-ms", "0"), 2),
                ("missing workspace", ["find", "--workspace", root / "missing", "--pattern", "", "--backend", backend, "--yes", "--json"], 1),
                ("invalid glob", ["find", "--workspace", workspace, "--pattern", "[", "--glob", "--backend", backend, "--yes", "--json"], 2),
                ("unsupported regex", ["find", "--workspace", workspace, "--pattern", "(?!a)", "--backend", backend, "--yes", "--json"], 2),
            ]
            for name, command, expected in validation_cases:
                marker.unlink(missing_ok=True)
                completed, payload, _ = run(harness, *command, env=override_env(backend, good))
                check(f"{backend} validation precedes spawn: {name}",
                      completed.returncode == expected and not marker.exists() and isinstance(payload, dict) and "error" in payload,
                      [completed.returncode, payload, completed.stderr.decode(), marker.exists()])

            sleeping = stub(f"sleeping-{backend}", "printf started > \"$HARNESS_STUB_MARKER\"\nexec sleep 5\n")
            marker.unlink(missing_ok=True)
            timed, timed_payload, wall = run(harness, *base(backend, "--timeout-ms", "100"),
                                             env=override_env(backend, sleeping))
            check(f"{backend} delegate timeout is end-to-end",
                  timed.returncode == 4 and wall < 3_000_000_000 and marker.exists() and isinstance(timed_payload, dict) and "error" in timed_payload,
                  [timed.returncode, timed_payload, timed.stderr.decode(), wall, marker.exists()])

            nonexecutable = stub(f"nonexecutable-{backend}", f"printf '%s\\n' '{empty}'\n", 0o644)
            denied, denied_payload, _ = run(harness, *base(backend), env=override_env(backend, nonexecutable))
            check(f"{backend} non-executable delegate is rejected",
                  denied.returncode == 2 and isinstance(denied_payload, dict) and "error" in denied_payload,
                  [denied.returncode, denied_payload, denied.stderr.decode()])

            directory_env = override_env(backend, root)
            directory, directory_payload, _ = run(harness, *base(backend), env=directory_env)
            check(f"{backend} directory delegate is rejected",
                  directory.returncode == 2 and isinstance(directory_payload, dict) and "error" in directory_payload,
                  [directory.returncode, directory_payload, directory.stderr.decode()])

            hostile = [
                ("garbage", "printf 'not-json\\n'\n"),
                ("false truncation", "printf '%s\\n' '{\"files\":[],\"truncated\":true}'\n"),
                ("unsorted", "printf '%s\\n' '{\"files\":[{\"path\":\"b\",\"kind\":\"file\"},{\"path\":\"a\",\"kind\":\"file\"}],\"truncated\":false}'\n"),
                ("duplicate", "printf '%s\\n' '{\"files\":[{\"path\":\"a\",\"kind\":\"file\"},{\"path\":\"a\",\"kind\":\"file\"}],\"truncated\":false}'\n"),
                ("conflicting kinds", "printf '%s\\n' '{\"files\":[{\"path\":\"a\",\"kind\":\"directory\"},{\"path\":\"a\",\"kind\":\"file\"}],\"truncated\":false}'\n"),
                ("noncanonical path", "printf '%s\\n' '{\"files\":[{\"path\":\"./a\",\"kind\":\"file\"}],\"truncated\":false}'\n"),
                ("escaping path", "printf '%s\\n' '{\"files\":[{\"path\":\"../a\",\"kind\":\"file\"}],\"truncated\":false}'\n"),
                ("invalid kind", "printf '%s\\n' '{\"files\":[{\"path\":\"a\",\"kind\":\"bogus\"}],\"truncated\":false}'\n"),
                (" excess entries", "printf '%s\\n' '{\"files\":[{\"path\":\"a\",\"kind\":\"file\"},{\"path\":\"b\",\"kind\":\"file\"}],\"truncated\":false}'\n"),
                ("oversized stdout", "head -c 1048577 /dev/zero | tr '\\000' x\n"),
                ("oversized stderr", f"printf '%s\\n' '{empty}'\nhead -c 1048577 /dev/zero | tr '\\000' x >&2\n"),
            ]
            for name, body in hostile:
                path = stub(f"hostile-{backend}-{name.strip().replace(' ', '-')}", body)
                completed, payload, _ = run(harness, *base(backend, "--limit", "1") if name == " excess entries" else base(backend),
                                            env=override_env(backend, path))
                check(f"{backend} hostile delegate: {name.strip()}",
                      completed.returncode == 2 and completed.stdout != b"not-json\n" and isinstance(payload, dict) and "error" in payload,
                      [completed.returncode, payload, completed.stderr.decode()[:300], len(completed.stdout)])

            wrong = run(helper, "--workspace", workspace, "--pattern", "", "--backend",
                        "fd" if backend == "native" else "native", "--yes", "--json", env=clean_env())
            check(f"direct {backend} helper refuses the other backend",
                  wrong[0].returncode == 2 and isinstance(wrong[1], dict) and "error" in wrong[1],
                  [wrong[0].returncode, wrong[1], wrong[0].stderr.decode()])

    report = {"harness": str(harness), "helpers": {k: str(v) for k, v in helpers.items()},
              "checks": checks, "passed": sum(c["ok"] for c in checks), "total": len(checks),
              "ok": all(c["ok"] for c in checks)}
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    print(f"{report['passed']}/{report['total']} modular find checks passed")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
