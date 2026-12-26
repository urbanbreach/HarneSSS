#!/usr/bin/env python3
"""Modular reachability and hostile-delegate checks for pick backends."""
import argparse
from pathlib import Path
import shlex
import subprocess
import sys
import time

from harness_support import ModularDelegateSuite, json_payload, run_json as run, write_report


def pick_value_checks(suite):
    value_args = ["--workspace", suite.workspace, "--file", "--json", "--yes"]
    core_value, _, _ = run(suite.core_only, suite.subcommand, *value_args, env=suite.clean_env())
    direct_value, _, _ = run(suite.dispatcher, *value_args, env=suite.clean_env())
    suite.check("file value shaped like --json stays plain across layers",
                (core_value.returncode, core_value.stdout, core_value.stderr) ==
                (direct_value.returncode, direct_value.stdout, direct_value.stderr) ==
                (1, b"", b"I/O error\n"),
                [core_value.returncode, core_value.stdout.decode(), core_value.stderr.decode(),
                 direct_value.returncode, direct_value.stdout.decode(), direct_value.stderr.decode()])

    core_usage, _, _ = run(suite.core_only, suite.subcommand, "--query", "--json", env=suite.clean_env())
    direct_usage, _, _ = run(suite.dispatcher, "--query", "--json", env=suite.clean_env())
    suite.check("query value shaped like --json does not select an envelope",
                core_usage.returncode == 1 and direct_usage.returncode == 2 and
                core_usage.stdout == direct_usage.stdout == b"" and
                b"\"error\"" not in core_usage.stderr + direct_usage.stderr,
                [core_usage.returncode, core_usage.stderr.decode(), direct_usage.returncode, direct_usage.stderr.decode()])


def pick_generation_check(suite):
    root, workspace = suite.root, suite.workspace
    generation_started = root / "generation-started"
    generation_release = root / "generation-release"
    generation_wrapper = suite.stub("fzf-generation-wrapper",
        f"printf started > {shlex.quote(str(generation_started))}\n"
        f"while [ ! -f {shlex.quote(str(generation_release))} ]; do sleep 0.01; done\n"
        f"exec {shlex.quote(str(suite.leaf))} \"$@\"\n")
    items = workspace / "items"
    items.write_bytes(b"original\0")
    generation_command = [suite.subcommand, "--workspace", workspace, "--file", "items", "--query", "original",
                          "--backend", "fzf", "--yes", "--json"]
    process = subprocess.Popen([str(suite.harness), *map(str, generation_command)], stdout=subprocess.PIPE,
                               stderr=subprocess.PIPE, env=suite.override_env("fzf", generation_wrapper))
    try:
        wait_until = time.monotonic() + 2.0
        while not generation_started.exists() and time.monotonic() < wait_until:
            time.sleep(0.01)
        if generation_started.exists():
            items.write_bytes(b"replacement\0")
            generation_release.touch()
        stdout, stderr = process.communicate(timeout=20)
        generation_payload = json_payload(stdout)
        expected_generation = {"items": [{"index": 0, "text": "original"}], "truncated": False}
        generation_detail = [process.returncode, generation_payload, stderr.decode()[:300]]
        suite.check("delegated leaf uses the dispatcher's immutable stdin snapshot",
                    generation_started.exists() and process.returncode == 0 and generation_payload == expected_generation,
                    generation_detail)
    finally:
        if process.poll() is None:
            process.kill()
            process.communicate()
        items.write_bytes(b"alpha\0beta\0alphabet\0")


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
    good_output = '{"items":[{"index":0,"text":"alpha"},{"index":2,"text":"alphabet"}],"truncated":false}'
    quoted_good = shlex.quote(good_output)

    def seed(workspace, root):
        (workspace / "items").write_bytes(b"alpha\0beta\0alphabet\0")
        (root / "outside").write_bytes(b"outside\0")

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
        ("stderr on success", f"printf '%s\\n' {quoted_good}\nprintf bad >&2\n"),
        ("oversized stderr", f"printf '%s\\n' {quoted_good}\nhead -c 1048577 /dev/zero | tr '\\000' x >&2\n"),
        ("nonzero fake success", f"printf '%s\\n' {quoted_good}\nprintf secret >&2\nexit 7\n"),
    ]
    suite = ModularDelegateSuite(
        harness=harness, dispatcher=dispatcher, leaf=fzf, native_root=native_root,
        suite_name="pick", leaf_name="fzf", backends=("native", "fzf"),
        env_prefix="HARNESS_PICK_",
        env_remove=("HARNESS_PICK_NATIVE", "HARNESS_PICK_FZF", "HARNESS_PICK_DELEGATING",
                    "HARNESS_PICK_CORE", "HARNESS_PICK_DEADLINE_NS", "HARNESS_PICK_SNAPSHOT_STDIN",
                    "HARNESS_STUB_MARKER", "HARNESS_TEST_SECRET"),
        subcommand="pick", file_name="items", query_args=("--query", "ap"), outside_file="../outside",
        seed=seed, good_output=good_output,
        invalid_cases=(("invalid limit", ("--limit", "0"), 2),),
        hostile_cases=hostile, secret="pick-secret-do-not-leak",
        check_reaped_child=True, before_backends=pick_value_checks, after_backends=pick_generation_check,
    )
    suite.run()
    report = suite.report()
    write_report(args.output, report)
    print(f"{report['passed']}/{report['total']} modular {suite.suite_name} checks passed")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
