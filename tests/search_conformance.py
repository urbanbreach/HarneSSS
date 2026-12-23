#!/usr/bin/env python3
"""Differential conformance for the production native and ripgrep search backends."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time

BACKENDS = ("native", "ripgrep")
MAX_OUTPUT_BYTES = 1024 * 1024


def invoke(harness: Path, workspace: Path, pattern: str, backend: str, *extra: str, prefix=()):
    command = [*prefix, str(harness), "search", "--workspace", str(workspace), "--pattern", pattern,
               "--backend", backend, "--json", *extra]
    started = time.perf_counter_ns()
    completed = subprocess.run(command, capture_output=True, timeout=20)
    wall_ns = time.perf_counter_ns() - started
    stdout = completed.stdout
    try:
        decoded = stdout.decode("utf-8")
        payload = json.loads(decoded) if decoded else None
    except (UnicodeDecodeError, json.JSONDecodeError):
        payload = {"invalid_stdout": stdout.decode("utf-8", errors="replace")}
    return {
        "code": completed.returncode,
        "payload": payload,
        "stderr": completed.stderr.decode("utf-8", errors="replace"),
        "stdout_bytes": len(stdout),
        "stdout_sha256": hashlib.sha256(stdout).hexdigest(),
        "wall_ns": wall_ns,
    }


def comparable(result):
    payload = result["payload"]
    if isinstance(payload, dict) and "matches" in payload:
        payload = {k: v for k, v in payload.items() if k != "backend"}
    return {"code": result["code"], "payload": payload}


def evidence_result(result):
    if result["stdout_bytes"] <= 4096:
        return result
    payload = result["payload"]
    summary = payload
    if isinstance(payload, dict) and "matches" in payload:
        summary = {
            "match_count": len(payload["matches"]),
            "truncated": payload.get("truncated"),
            "first_match": payload["matches"][0] if payload["matches"] else None,
        }
        if summary["first_match"] is not None:
            summary["first_match"] = dict(summary["first_match"])
            summary["first_match"]["text"] = f"<{len(summary['first_match']['text'])} bytes>"
    return {**result, "payload": summary}


def canonical_match(path, text):
    payload = {"matches": [{"path": path, "line": 1, "column": 1, "text": text}], "truncated": False}
    return json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8") + b"\n"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--harness", type=Path, default=Path("./harness"))
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    harness = args.harness.resolve()
    records = []
    failures = []
    independent_failures = []

    def record(name, results, expected_codes=None, require_equal=True):
        equal = comparable(results["native"]) == comparable(results["ripgrep"])
        item = {
            "case": name,
            "results": {b: evidence_result(results[b]) for b in BACKENDS},
            "equal": equal,
        }
        item["require_equal"] = require_equal
        if expected_codes is not None:
            item["expected_codes"] = expected_codes
            item["codes_ok"] = all(results[b]["code"] == code for b, code in expected_codes.items())
        else:
            item["codes_ok"] = equal
        item["ok"] = item["codes_ok"] and (equal or not require_equal)
        records.append(item)
        print(f"{'ok' if item['ok'] else 'FAIL'}: {name}")
        if not item["ok"]:
            failures.append(item)

    def fail_independent(case, detail):
        item = {"case": case + " (independent)", "detail": detail}
        independent_failures.append(item)
        failures.append(item)
        for record_item in reversed(records):
            if record_item["case"] == case:
                record_item["ok"] = False
                break
        print(f"FAIL: {case} (independent): {detail}")

    def expect_matches(case, results, expected):
        for backend in BACKENDS:
            payload = results[backend]["payload"]
            actual = payload.get("matches") if isinstance(payload, dict) else None
            if actual != expected:
                fail_independent(case, {"backend": backend, "expected": expected, "actual": actual})

    with tempfile.TemporaryDirectory(prefix="harness search conformance ") as temporary:
        base = Path(temporary)
        isolated_home = base / "isolated-home"
        global_git = isolated_home / ".config" / "git"
        global_git.mkdir(parents=True)
        (global_git / "ignore").write_text("global-secret.txt\n")
        os.environ["HOME"] = str(isolated_home)
        os.environ["XDG_CONFIG_HOME"] = str(isolated_home / ".config")
        os.environ["GIT_CONFIG_NOSYSTEM"] = "1"
        root = base / "workspace with spaces"
        root.mkdir()
        subprocess.run(["git", "init", "-q", str(root)], check=True)
        (root / "dir").mkdir()
        (root / ".hidden-dir").mkdir()
        outside = base / "outside"
        outside.mkdir()
        (outside / "escape.txt").write_text("foo-outside\n")
        files = {
            "a.txt": "alpha\nfoo12 foo34\nlast foo5\n",
            "dir/b.txt": "foo99\nnothing\n",
            "dir/c.md": "Foo case\nfoo7\n",
            "colon:name.txt": "foo88\n",
            "unicode.txt": "éfoo42\n",
            ".hidden.txt": "foo100\n",
            ".hidden-dir/secret.txt": "foo101\n",
            "ignored.txt": "foo102\n",
            "gitignored.txt": "foo103\n",
            "global-secret.txt": "foo104\n",
            ".ignore": "ignored.txt\n",
            ".gitignore": "gitignored.txt\n",
        }
        for name, content in files.items():
            path = root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content)
        (root / "binary.bin").write_bytes(b"foo-before\x00foo-after\n")
        (root / "invalid.bin").write_bytes(b"valid foo-before\n\xfffoo-after\n")
        (root / "nonmatching-invalid.bin").write_bytes(b"foo-valid\n\xff-not-match\n")
        (root / "large.txt").write_text("foo-large\n" + ("x" * (1024 * 1024)))
        (root / "crlf.txt").write_bytes(b"foo12\r\nfoo34\r\n")
        (root / "advanced.txt").write_text("foobar\nfoofoo\n")
        os.symlink(root / "a.txt", root / "link.txt")
        os.symlink(outside, root / "escape-dir")
        os.symlink(root / "dir", root / "internal-dir")

        for pattern in ("foo12", "foo", "foo[0-9]+", "foo[0-9]+|Foo", "fo+", "foo|Foo", "foo|", "a*",
                        "éfoo", "^", "$", "^$", "foo34$", "\\r$", "\\x0D$", "(?<=foo)bar", "(foo)\\1",
                        "Foo", "does-not-exist"):
            results = {b: invoke(harness, root, pattern, b, "--yes") for b in BACKENDS}
            record(f"matches {pattern!r}", results, expected_codes={"native": 0, "ripgrep": 0})
            if pattern == "foo12":
                expect_matches(f"matches {pattern!r}", results, [
                    {"path": "a.txt", "line": 2, "column": 1, "text": "foo12 foo34"},
                    {"path": "crlf.txt", "line": 1, "column": 1, "text": "foo12"},
                ])

        empty_root = base / "empty matches"
        empty_root.mkdir()
        (empty_root / "empty.txt").write_text("foo\n")
        empty_expectations = {
            "foo|": [{"path": "empty.txt", "line": 1, "column": 1, "text": "foo"}],
            "a*": [{"path": "empty.txt", "line": 1, "column": column, "text": "foo"} for column in (1, 2, 3, 4)],
        }
        for pattern, expected in empty_expectations.items():
            case = f"empty-match iteration {pattern!r}"
            results = {b: invoke(harness, empty_root, pattern, b, "--yes") for b in BACKENDS}
            record(case, results, expected_codes={"native": 0, "ripgrep": 0})
            expect_matches(case, results, expected)

        unicode_empty_root = base / "unicode empty matches"
        unicode_empty_root.mkdir()
        (unicode_empty_root / "unicode.txt").write_text("éfoo42\n")
        unicode_empty_expectations = {
            "foo|": (1, 2, 3, 7, 8),
            "a*": (1, 2, 3, 4, 5, 6, 7, 8),
        }
        for pattern, columns in unicode_empty_expectations.items():
            case = f"unicode empty-match iteration {pattern!r}"
            results = {b: invoke(harness, unicode_empty_root, pattern, b, "--yes") for b in BACKENDS}
            record(case, results, expected_codes={"native": 0, "ripgrep": 0})
            expected = [{"path": "unicode.txt", "line": 1, "column": column, "text": "éfoo42"} for column in columns]
            expect_matches(case, results, expected)

        utf_expectations = {
            "foo-before": [{"path": "invalid.bin", "line": 1, "column": 7, "text": "valid foo-before"}],
            "foo-after": [],
            "foo-valid": [{"path": "nonmatching-invalid.bin", "line": 1, "column": 1, "text": "foo-valid"}],
        }
        for pattern, expected in utf_expectations.items():
            case = f"per-line UTF-8 filtering {pattern!r}"
            results = {b: invoke(harness, root, pattern, b, "--yes") for b in BACKENDS}
            record(case, results, expected_codes={"native": 0, "ripgrep": 0})
            expect_matches(case, results, expected)

        global_case = "global gitignore exclusion"
        global_results = {b: invoke(harness, root, "foo104", b, "--yes") for b in BACKENDS}
        record(global_case, global_results, expected_codes={"native": 0, "ripgrep": 0})
        expect_matches(global_case, global_results, [])

        def write_ambiguous(workspace, content):
            descriptor = os.open(os.fsencode(workspace) + b"/bad-\xff.txt", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(descriptor, "wb") as ambiguous_file:
                ambiguous_file.write(content)

        ambiguous = base / "ambiguous path"
        ambiguous.mkdir()
        (ambiguous / "valid.txt").write_text("foo-valid\n")
        write_ambiguous(ambiguous, b"foo-ambiguous\n")
        ambiguous_case = "ambiguous non-UTF-8 path is an error"
        ambiguous_results = {b: invoke(harness, ambiguous, "foo", b, "--yes") for b in BACKENDS}
        record(ambiguous_case, ambiguous_results, expected_codes={"native": 2, "ripgrep": 2})
        for backend in BACKENDS:
            payload = ambiguous_results[backend]["payload"]
            if not isinstance(payload, dict) or "error" not in payload or "matches" in payload:
                fail_independent(ambiguous_case, {"backend": backend, "payload": payload})

        nonmatching_ambiguous = base / "nonmatching ambiguous path"
        nonmatching_ambiguous.mkdir()
        (nonmatching_ambiguous / "valid.txt").write_text("foo-valid\n")
        write_ambiguous(nonmatching_ambiguous, b"nothing\n")
        nonmatching_case = "nonmatching ambiguous path fails closed natively"
        nonmatching_results = {b: invoke(harness, nonmatching_ambiguous, "foo-valid", b, "--yes") for b in BACKENDS}
        record(nonmatching_case, nonmatching_results, expected_codes={"native": 2, "ripgrep": 0}, require_equal=False)
        native_payload = nonmatching_results["native"]["payload"]
        if not isinstance(native_payload, dict) or "error" not in native_payload:
            fail_independent(nonmatching_case, {"backend": "native", "payload": native_payload})
        expected_nonmatching = [{"path": "valid.txt", "line": 1, "column": 1, "text": "foo-valid"}]
        if nonmatching_results["ripgrep"]["payload"].get("matches") != expected_nonmatching:
            fail_independent(nonmatching_case, {"backend": "ripgrep", "expected": expected_nonmatching,
                                                 "actual": nonmatching_results["ripgrep"]["payload"]})

        # Native rejects an invalid name during directory enumeration before ignore filtering.
        # This fail-closed difference is intentional and kept visible rather than claimed as equality.
        ignored_ambiguous = base / "ignored ambiguous path"
        ignored_ambiguous.mkdir()
        subprocess.run(["git", "init", "-q", str(ignored_ambiguous)], check=True)
        (ignored_ambiguous / ".gitignore").write_text("*.txt\n")
        (ignored_ambiguous / "valid.md").write_text("foo-valid\n")
        write_ambiguous(ignored_ambiguous, b"foo-ignored\n")
        ignored_case = "ignored ambiguous path fails closed natively"
        ignored_results = {b: invoke(harness, ignored_ambiguous, "foo", b, "--yes") for b in BACKENDS}
        record(ignored_case, ignored_results, expected_codes={"native": 2, "ripgrep": 0}, require_equal=False)
        native_payload = ignored_results["native"]["payload"]
        if not isinstance(native_payload, dict) or "error" not in native_payload:
            fail_independent(ignored_case, {"backend": "native", "payload": native_payload})
        expected_ignored = [{"path": "valid.md", "line": 1, "column": 1, "text": "foo-valid"}]
        if ignored_results["ripgrep"]["payload"].get("matches") != expected_ignored:
            fail_independent(ignored_case, {"backend": "ripgrep", "expected": expected_ignored,
                                             "actual": ignored_results["ripgrep"]["payload"]})

        exact_root = base / "exact file-size boundary"
        exact_root.mkdir()
        exact_payload = b"foo-exact\n"
        exact_prefix = (b"x\n" * 1000) + exact_payload
        remaining = 1024 * 1024 - len(exact_prefix)
        (exact_root / "exact-limit.txt").write_bytes(exact_prefix + b"x" * (remaining - 1) + b"\n")
        exact_results = {b: invoke(harness, exact_root, "foo-exact", b, "--yes") for b in BACKENDS}
        record("exact file-size boundary", exact_results, expected_codes={"native": 0, "ripgrep": 0})
        expect_matches("exact file-size boundary", exact_results, [
            {"path": "exact-limit.txt", "line": 1001, "column": 1, "text": "foo-exact"},
        ])

        results = {b: invoke(harness, root, "foo", b, "--yes", "--limit", "1") for b in BACKENDS}
        record("match limit and truncation", results, expected_codes={"native": 0, "ripgrep": 0})
        for backend in BACKENDS:
            payload = results[backend]["payload"]
            if not payload.get("truncated") or len(payload.get("matches", [])) != 1:
                fail_independent("match limit and truncation", {"backend": backend, "payload": payload})

        all_case = "shared file-filter result"
        all_results = {b: invoke(harness, root, "foo", b, "--yes", "--limit", "512") for b in BACKENDS}
        record(all_case, all_results, expected_codes={"native": 0, "ripgrep": 0})
        forbidden = (".hidden", "ignored.txt", "gitignored.txt", "global-secret.txt", "binary.bin",
                     "large.txt", "link.txt", "escape", "internal-dir")
        for backend in BACKENDS:
            matches = all_results[backend]["payload"].get("matches", [])
            leaked = [m for m in matches if any(marker in m["path"] for marker in forbidden) or "foo-after" in m["text"]]
            if leaked:
                fail_independent(all_case, {"backend": backend, "leaked": leaked})

        if shutil.which("prlimit"):
            limited = {b: invoke(harness, root, "foo", b, "--yes", prefix=("prlimit", "--nofile=17", "--")) for b in BACKENDS}
            record("descriptor-limited workers", limited, expected_codes={"native": 0, "ripgrep": 0})

        error_cases = [
            ("permission required", "foo", root, (), 3),
            ("invalid regex", "[", root, ("--yes",), 2),
            ("literal newline pattern", "foo\nbar", root, ("--yes",), 2),
            ("missing workspace", "foo", base / "missing", ("--yes",), 1),
            ("zero limit", "foo", root, ("--yes", "--limit", "0"), 2),
            ("excessive limit", "foo", root, ("--yes", "--limit", "513"), 2),
            ("zero timeout", "foo", root, ("--yes", "--timeout-ms", "0"), 2),
        ]
        for name, pattern, workspace, extra, code in error_cases:
            results = {b: invoke(harness, workspace, pattern, b, *extra) for b in BACKENDS}
            record(name, results, expected_codes={"native": code, "ripgrep": code})

        if not hasattr(os, "geteuid") or os.geteuid() != 0:
            unreadable = base / "unreadable file"
            unreadable.mkdir()
            (unreadable / "a.txt").write_text("foo-readable\n")
            secret = unreadable / "secret.txt"
            secret.write_text("foo-secret\n")
            secret.chmod(0)
            try:
                unreadable_results = {b: invoke(harness, unreadable, "foo", b, "--yes") for b in BACKENDS}
            finally:
                secret.chmod(0o600)
            record("unreadable file is a normalized operational error", unreadable_results,
                   expected_codes={"native": 2, "ripgrep": 2})

        # Calibrate against an independent canonical encoding, then hit the newline-inclusive limit exactly.
        boundary_base = len(canonical_match("boundary.txt", "foo"))
        exact_text = "foo" + ("x" * (MAX_OUTPUT_BYTES - boundary_base))
        exact_encoded = canonical_match("boundary.txt", exact_text)
        assert len(exact_encoded) == MAX_OUTPUT_BYTES
        assert len(exact_text.encode("utf-8")) + 1 <= MAX_OUTPUT_BYTES
        boundary = base / "exact output boundary"
        boundary.mkdir()
        (boundary / "boundary.txt").write_text(exact_text + "\n")
        raw_rg = subprocess.run([
            "/usr/bin/rg", "--json", "--no-config", "--crlf", "--with-filename", "--line-number",
            "--column", "--color", "never", "--max-filesize", "1048576", "--", "foo", ".",
        ], cwd=boundary, capture_output=True, timeout=20)
        boundary_case = "exact output boundary with raw JSON overhead"
        boundary_results = {b: invoke(harness, boundary, "foo", b, "--yes", "--limit", "512") for b in BACKENDS}
        record(boundary_case, boundary_results, expected_codes={"native": 0, "ripgrep": 0})
        if raw_rg.returncode != 0 or len(raw_rg.stdout) <= MAX_OUTPUT_BYTES:
            fail_independent(boundary_case, {"raw_rg_code": raw_rg.returncode, "raw_rg_bytes": len(raw_rg.stdout)})
        for backend in BACKENDS:
            result = boundary_results[backend]
            payload = result["payload"]
            if result["stdout_bytes"] != MAX_OUTPUT_BYTES or payload.get("matches") != [
                {"path": "boundary.txt", "line": 1, "column": 1, "text": exact_text}
            ]:
                fail_independent(boundary_case, {"backend": backend, "stdout_bytes": result["stdout_bytes"],
                                                   "match_count": len(payload.get("matches", []))})

        over_boundary = base / "over output boundary"
        over_boundary.mkdir()
        (over_boundary / "boundary.txt").write_text(exact_text + "x\n")
        over_case = "one byte over output boundary"
        over_results = {b: invoke(harness, over_boundary, "foo", b, "--yes", "--limit", "512") for b in BACKENDS}
        record(over_case, over_results, expected_codes={"native": 2, "ripgrep": 2})
        for backend in BACKENDS:
            payload = over_results[backend]["payload"]
            if not isinstance(payload, dict) or "error" not in payload or "matches" in payload:
                fail_independent(over_case, {"backend": backend, "payload": payload})

        # Each file is below the 1 MiB per-file ceiling; aggregate JSON exceeds the 1 MiB output ceiling.
        oversized = base / "oversized output"
        oversized.mkdir()
        line = "foo" + ("x" * 2045) + "\n"
        for file_index in range(6):
            (oversized / f"{file_index}.txt").write_text(line * 100)
        results = {b: invoke(harness, oversized, "foo", b, "--yes", "--limit", "512") for b in BACKENDS}
        record("aggregate output byte limit", results, expected_codes={"native": 2, "ripgrep": 2})

        # A PCRE budget refusal must be computed by the linear fallback, not reported as a no-match.
        regex_budget = base / "linear regex budget"
        regex_budget.mkdir()
        (regex_budget / "long-a.txt").write_text("a" * 100_000 + "\n")
        budget_case = "nested quantifier budget falls back to linear no-match"
        budget_results = {b: invoke(harness, regex_budget, "(a+)+b", b, "--yes") for b in BACKENDS}
        record(budget_case, budget_results, expected_codes={"native": 0, "ripgrep": 0})
        expect_matches(budget_case, budget_results, [])

        # This backreference has no linear fallback. Blood's smaller PCRE budget must fail explicitly;
        # rg may finish under its own different limit, so this is intentionally not an equality case.
        pcre_only = base / "PCRE-only regex budget"
        pcre_only.mkdir()
        (pcre_only / "long-a.txt").write_text("a" * 50_000 + "\n")
        pcre_pattern = "(b+)" + ("a" * 4000) + r"\1"
        pcre_case = "PCRE-only budget exhaustion is explicit"
        pcre_results = {b: invoke(harness, pcre_only, pcre_pattern, b, "--yes", "--timeout-ms", "10000") for b in BACKENDS}
        record(pcre_case, pcre_results, expected_codes={"native": 2}, require_equal=False)
        native_payload = pcre_results["native"]["payload"]
        if not isinstance(native_payload, dict) or "error" not in native_payload or "matches" in native_payload:
            fail_independent(pcre_case, {"backend": "native", "payload": native_payload})

        # Alternation can distinguish leftmost-first from leftmost-longest. It must never use the
        # linear fallback after a PCRE budget refusal, even when rg finishes under its own limit.
        alternation_case = "ambiguous alternation budget refuses linear fallback"
        alternation_results = {b: invoke(harness, regex_budget, "(a+)+b|foobar", b, "--yes", "--timeout-ms", "10000") for b in BACKENDS}
        record(alternation_case, alternation_results, expected_codes={"native": 2}, require_equal=False)
        native_payload = alternation_results["native"]["payload"]
        if not isinstance(native_payload, dict) or "error" not in native_payload or "matches" in native_payload:
            fail_independent(alternation_case, {"backend": "native", "payload": native_payload})

        # A deterministic deadline workload: about 24 MB cannot be traversed within 1 ms here.
        deadline = base / "deadline"
        deadline.mkdir()
        block = ("abcde" * 20000) + "\n"
        for file_index in range(24):
            (deadline / f"{file_index}.txt").write_text(block * 10)
        deadline_case = "deadline cancellation"
        results = {b: invoke(harness, deadline, "zzzz-not-present", b, "--yes", "--timeout-ms", "1") for b in BACKENDS}
        record(deadline_case, results, expected_codes={"native": 4, "ripgrep": 4})
        for backend in BACKENDS:
            if results[backend]["wall_ns"] >= 5_000_000_000:
                fail_independent(deadline_case, {"backend": backend, "wall_ns": results[backend]["wall_ns"]})

    passed = sum(1 for item in records if item["ok"])
    evidence = {
        "harness": str(harness),
        "cases": len(records),
        "passed": passed,
        "failures": failures,
        "independent_failure_count": len(independent_failures),
        "records": records,
    }
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(evidence, indent=2, sort_keys=True) + "\n")
    print(f"{passed}/{len(records)} search cases passed; independent failures={len(independent_failures)}")
    return 1 if failures or passed != len(records) else 0


if __name__ == "__main__":
    sys.exit(main())
