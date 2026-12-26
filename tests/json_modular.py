#!/usr/bin/env python3
"""Modular reachability and hostile-delegate checks for JSON backends."""
import argparse
from pathlib import Path
import shlex
import sys

from harness_support import ModularDelegateSuite, write_report


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("harness", type=Path)
    parser.add_argument("dispatcher", type=Path)
    parser.add_argument("jq", type=Path)
    parser.add_argument("--native-root", type=Path, default=Path("./harness-native"))
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    harness, dispatcher, jq = args.harness.resolve(), args.dispatcher.resolve(), args.jq.resolve()
    native_root = args.native_root.resolve()
    good_output = '{"a":2,"b":1}'
    quoted_good = shlex.quote(good_output)

    def seed(workspace, root):
        (workspace / "input.json").write_text('{"b":1,"a":2}')
        (root / "outside.json").write_text('{"outside":true}')

    hostile = [
        ("garbage", "printf 'not-json\\n'\n"),
        ("unsorted", "printf '%s\\n' '{\"b\":1,\"a\":2}'\n"),
        ("duplicate", "printf '%s\\n' '{\"a\":1,\"a\":2}'\n"),
        ("exponent", "printf '%s\\n' '1e2'\n"),
        ("multiple values", "printf '%s\\n%s\\n' '{}' '{}'\n"),
        ("oversized stdout", "head -c 1048577 /dev/zero | tr '\\000' x\n"),
        ("stderr on success", f"printf '%s\\n' {quoted_good}\nprintf bad >&2\n"),
        ("oversized stderr", f"printf '%s\\n' {quoted_good}\nhead -c 1048577 /dev/zero | tr '\\000' x >&2\n"),
        ("nonzero fake success", f"printf '%s\\n' {quoted_good}\nprintf secret >&2\nexit 7\n"),
    ]
    suite = ModularDelegateSuite(
        harness=harness, dispatcher=dispatcher, leaf=jq, native_root=native_root,
        suite_name="JSON", leaf_name="jq", backends=("native", "jq"),
        env_prefix="HARNESS_JSON_",
        env_remove=("HARNESS_JSON_NATIVE", "HARNESS_JSON_JQ", "HARNESS_JSON_DELEGATING",
                    "HARNESS_JSON_CORE", "HARNESS_STUB_MARKER", "HARNESS_TEST_SECRET"),
        subcommand="json", file_name="input.json", query_args=(), outside_file="../outside.json",
        seed=seed, good_output=good_output,
        invalid_cases=(("invalid filter", ("--filter", ".a["), 2),),
        hostile_cases=hostile, secret="json-secret-do-not-leak",
    )
    suite.run()
    report = suite.report()
    write_report(args.output, report)
    print(f"{report['passed']}/{report['total']} modular {suite.suite_name} checks passed")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
