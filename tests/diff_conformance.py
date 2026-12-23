#!/usr/bin/env python3
"""Independent oracle and four-path conformance for structured diff."""
import argparse
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import random
import subprocess
import sys
import tempfile

PATHS = ("native-direct", "git-direct", "native-delegated", "git-delegated")
MAX_INPUT = 1024 * 1024
MAX_OUTPUT = 1024 * 1024
MAX_LINES = 65_536
MAX_DP_CELLS = 1_000_000
MESSAGES = {1: "I/O error", 2: "Invalid argument", 3: "Permission denied", 4: "Operation timed out"}


class Invalid(Exception):
    pass


@dataclass
class Snapshot:
    data: bytes
    lines: list[str]
    final_newline: bool


def snapshot(data):
    if len(data) > MAX_INPUT or b"\0" in data:
        raise Invalid("input bytes")
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as error:
        raise Invalid("UTF-8") from error
    final_newline = bool(data) and data.endswith(b"\n")
    if not data:
        lines = []
    else:
        lines = text.split("\n")
        if final_newline:
            lines.pop()
    if len(lines) > MAX_LINES:
        raise Invalid("line count")
    return Snapshot(data, lines, final_newline)


def serialize(lines, final_newline):
    if not lines:
        if final_newline:
            raise Invalid("empty final newline")
        return b""
    return "\n".join(lines).encode("utf-8") + (b"\n" if final_newline else b"")


def emit_equal(operations, count):
    if not count:
        return
    if operations and operations[-1]["op"] == "=":
        operations[-1]["count"] += count
    else:
        operations.append({"op": "=", "count": count})


def native_operations(old, new):
    n, m = len(old.lines), len(new.lines)
    operations = []
    if (n + 1) * (m + 1) <= MAX_DP_CELLS:
        columns = m + 1
        dp = [[0] * columns for _ in range(n + 1)]
        for i in range(n - 1, -1, -1):
            for j in range(m - 1, -1, -1):
                if old.lines[i] == new.lines[j]:
                    dp[i][j] = dp[i + 1][j + 1] + 1
                else:
                    dp[i][j] = max(dp[i + 1][j], dp[i][j + 1])
        i = j = 0
        while i < n or j < m:
            if i < n and j < m and old.lines[i] == new.lines[j]:
                emit_equal(operations, 1)
                i += 1
                j += 1
            elif i < n and (j == m or dp[i + 1][j] >= dp[i][j + 1]):
                operations.append({"op": "-", "text": old.lines[i]})
                i += 1
            else:
                operations.append({"op": "+", "text": new.lines[j]})
                j += 1
    else:
        prefix = 0
        while prefix < n and prefix < m and old.lines[prefix] == new.lines[prefix]:
            prefix += 1
        emit_equal(operations, prefix)
        old_end, new_end = n, m
        suffix = 0
        while old_end > prefix and new_end > prefix and old.lines[old_end - 1] == new.lines[new_end - 1]:
            old_end -= 1
            new_end -= 1
            suffix += 1
        for line in old.lines[prefix:old_end]:
            operations.append({"op": "-", "text": line})
        for line in new.lines[prefix:new_end]:
            operations.append({"op": "+", "text": line})
        emit_equal(operations, suffix)
    return operations


def apply_forward(source, operations):
    output = []
    cursor = 0
    for operation in operations:
        kind = operation["op"]
        if kind == "=":
            count = operation["count"]
            if count <= 0 or cursor + count > len(source):
                raise Invalid("equal range")
            output.extend(source[cursor:cursor + count])
            cursor += count
        elif kind == "-":
            if cursor >= len(source) or source[cursor] != operation["text"]:
                raise Invalid("delete")
            cursor += 1
        elif kind == "+":
            output.append(operation["text"])
        else:
            raise Invalid("operation")
    if cursor != len(source):
        raise Invalid("unconsumed source")
    return output


def apply_reverse(source, operations):
    output = []
    cursor = 0
    for operation in operations:
        kind = operation["op"]
        if kind == "=":
            count = operation["count"]
            if count <= 0 or cursor + count > len(source):
                raise Invalid("reverse equal range")
            output.extend(source[cursor:cursor + count])
            cursor += count
        elif kind == "-":
            output.append(operation["text"])
        elif kind == "+":
            if cursor >= len(source) or source[cursor] != operation["text"]:
                raise Invalid("reverse insert")
            cursor += 1
        else:
            raise Invalid("operation")
    if cursor != len(source):
        raise Invalid("unconsumed reverse source")
    return output


def expected(old_data, new_data):
    old, new = snapshot(old_data), snapshot(new_data)
    operations = native_operations(old, new)
    if apply_forward(old.lines, operations) != new.lines:
        raise Invalid("oracle forward lines")
    if apply_reverse(new.lines, operations) != old.lines:
        raise Invalid("oracle reverse lines")
    if serialize(apply_forward(old.lines, operations), new.final_newline) != new.data:
        raise Invalid("oracle forward bytes")
    if serialize(apply_reverse(new.lines, operations), old.final_newline) != old.data:
        raise Invalid("oracle reverse bytes")
    result = {"operations": operations, "old_final_newline": old.final_newline,
              "new_final_newline": new.final_newline}
    encoded = json.dumps(result, ensure_ascii=False, separators=(",", ":")).replace("\x7f", "\\u007f")
    output = encoded.encode("utf-8") + b"\n"
    if len(output) > MAX_OUTPUT:
        raise Invalid("output bytes")
    return output


def clean_env():
    env = os.environ.copy()
    for key in list(env):
        if key.startswith("HARNESS_DIFF"):
            env.pop(key, None)
    env.pop("HARNESS_TEST_SECRET", None)
    env["LANG"] = "C.UTF-8"
    env["LC_ALL"] = "C.UTF-8"
    return env


def invoke(harness, diff, workspace, old, new, backend, path, extra=(), permitted=True,
           json_flag=True, env=None, timeout=30):
    direct = path.endswith("-direct")
    command = [str(diff if direct else harness)]
    if not direct:
        command.append("diff")
    command += ["--workspace", str(workspace), "--old", str(old), "--new", str(new), "--backend", backend]
    if permitted:
        command.append("--yes")
    if json_flag:
        command.append("--json")
    command += list(extra)
    completed = subprocess.run(command, capture_output=True, env=env or clean_env(), timeout=timeout)
    try:
        payload = json.loads(completed.stdout) if completed.stdout else None
    except (UnicodeDecodeError, json.JSONDecodeError):
        payload = {"invalid_stdout": completed.stdout.decode("utf-8", errors="replace")}
    return {"code": completed.returncode, "stdout": completed.stdout, "stderr": completed.stderr,
            "payload": payload, "command": command, "sha256": hashlib.sha256(completed.stdout).hexdigest()}


def evidence(result):
    payload = result["payload"]
    if result["stdout"] and len(result["stdout"]) > 4096:
        payload = {"bytes": len(result["stdout"]), "sha256": result["sha256"]}
    return {"code": result["code"], "payload": payload,
            "stderr": result["stderr"].decode("utf-8", errors="replace")[:500],
            "stdout_bytes": len(result["stdout"]), "stdout_sha256": result["sha256"]}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--harness", type=Path, default=Path("./harness"))
    parser.add_argument("--diff", type=Path, default=Path("./harness-diff"))
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    harness, diff = args.harness.resolve(), args.diff.resolve()
    records = []
    failures = []
    command_count = 0

    def run_all(workspace, old, new, extra=(), permitted=True, json_flag=True, selected=PATHS):
        nonlocal command_count
        results = {}
        for path in selected:
            backend = "native" if path.startswith("native-") else "git"
            results[path] = invoke(harness, diff, workspace, old, new, backend, path, extra,
                                   permitted, json_flag)
        command_count += len(results)
        return results

    def record(name, results, ok, detail=None):
        item = {"case": name, "ok": bool(ok), "results": {path: evidence(result) for path, result in results.items()}}
        if detail is not None:
            item["detail"] = detail
        records.append(item)
        print(f"{'ok' if item['ok'] else 'FAIL'}: {name}")
        if not item["ok"]:
            failures.append(item)

    def success(name, results, wanted):
        good = all(result["code"] == 0 and result["stdout"] == wanted and not result["stderr"]
                   for result in results.values())
        good &= len({result["stdout"] for result in results.values()}) == 1
        record(name, results, good, None if good else {path: evidence(result) for path, result in results.items()})

    def error(name, results, code=2, json_flag=True):
        wanted = (json.dumps({"error": {"kind": MESSAGES[code]}}, separators=(",", ":")) + "\n").encode()
        good = all(result["code"] == code for result in results.values())
        if json_flag:
            good &= all(result["stdout"] == wanted and not result["stderr"] for result in results.values())
        else:
            good &= all(result["stdout"] == b"" and result["stderr"] == (MESSAGES[code] + "\n").encode()
                        for result in results.values())
        good &= len({(result["code"], result["stdout"], result["stderr"]) for result in results.values()}) == 1
        record(name, results, good, None if good else {path: evidence(result) for path, result in results.items()})

    with tempfile.TemporaryDirectory(prefix="harness diff conformance ") as temporary:
        base = Path(temporary)
        root = base / "workspace with spaces"
        root.mkdir()

        def case(name, old_data, new_data, extra=(), json_flag=True):
            (root / "old.txt").write_bytes(old_data)
            (root / "new.txt").write_bytes(new_data)
            results = run_all(root, "old.txt", "new.txt", extra, json_flag=json_flag)
            try:
                wanted = expected(old_data, new_data)
            except Invalid:
                error(name, results, 2, json_flag)
            else:
                if json_flag or wanted:
                    success(name, results, wanted)

        valid = {
            "identical": (b"a\nb\n", b"a\nb\n"),
            "insert": (b"", b"a\n"),
            "delete": (b"a\n", b""),
            "replace": (b"a\nb\nc\n", b"a\nx\nc\n"),
            "scattered": (b"a\nb\nc\nd\ne\nf\ng\nh\n", b"a\nB\nc\nd\nE\nf\ng\nH\n"),
            "empty": (b"", b""),
            "empty-to-newline": (b"", b"\n"),
            "newline-to-empty": (b"\n", b""),
            "newline-identical": (b"\n", b"\n"),
            "eof-old": (b"a", b"a\n"),
            "eof-new": (b"a\n", b"a"),
            "eof-both": (b"a", b"b"),
            "crlf": (b"a\r\nb\r\n", b"a\r\nb\n"),
            "unicode": ("é\n𐀀\n\u2028\n\x7f\n".encode(), "é\n𐀀\nchanged\n\x7f\n".encode()),
            "controls": (b"a\tb\b\f\r\n", b"a\tb\b\f\n"),
            "repetitive": (b"a\n" * 30, b"a\n" * 15 + b"b\n" + b"a\n" * 14),
            "dp-tie": (b"a\nb", b"b\na"),
            "large-fallback": (b"a\n" * 1001, b"a\n" * 500 + b"b\n" + b"a\n" * 500),
            "large-identical-fallback": (b"z\n" * 1001, b"z\n" * 1001),
            "multiple-hunks": (b"".join(f"line-{index}\n".encode() for index in range(30)),
                               b"".join((f"changed-{index}\n" if index in (2, 25) else f"line-{index}\n").encode()
                                        for index in range(30))),
            "hunk-heading": (b"int main() {\n  old_call();\n  return 0;\n}\n",
                             b"int main() {\n  new_call();\n  return 0;\n}\n"),
            "header-like-lines": (b"@@ fake\n--- a/old\n\\ No newline at end of file\n",
                                  b"@@ fake\n--- a/old\n\\ changed\n"),
            "eof-context-marker": (b"int x;\nlast", b"int y;\nlast"),
        }
        for name, (old_data, new_data) in valid.items():
            case(name, old_data, new_data)

        (root / "same.txt").write_bytes(b"same\npath\n")
        same_results = run_all(root, "same.txt", "same.txt")
        success("same path", same_results, expected(b"same\npath\n", b"same\npath\n"))
        case("success without json flag", b"a\n", b"b\n", json_flag=False)

        random.seed(303)
        alphabet = ["", "a", "b", "é", "\r", "\x7f", "𐀀"]
        for index in range(12):
            old_lines = [random.choice(alphabet) for _ in range(random.randrange(0, 8))]
            new_lines = [random.choice(alphabet) for _ in range(random.randrange(0, 8))]
            old_data = serialize(old_lines, bool(old_lines) and random.choice((False, True)))
            new_data = serialize(new_lines, bool(new_lines) and random.choice((False, True)))
            case(f"seeded random {index}", old_data, new_data)

        exact_input = b"x" * MAX_INPUT
        case("exact input boundary", exact_input, exact_input)
        case("over input boundary", exact_input + b"x", exact_input + b"x")
        exact_lines = b"\n" * MAX_LINES
        case("exact line boundary", exact_lines, exact_lines)
        case("over line boundary", b"\n" * (MAX_LINES + 1), b"\n" * (MAX_LINES + 1))

        base_output = len(expected(b"", b"x"))
        exact_line_length = MAX_OUTPUT - base_output + 1
        exact_line = b"x" * exact_line_length
        exact_output = expected(b"", exact_line)
        assert len(exact_output) == MAX_OUTPUT and len(exact_line) <= MAX_INPUT
        case("exact output boundary", b"", exact_line)
        case("over output boundary", b"", exact_line + b"x")

        case("invalid UTF-8 old", b"\xff", b"a\n")
        case("invalid UTF-8 new", b"a\n", b"\xff")
        case("UTF-8 surrogate", b"\xed\xa0\x80", b"a\n")
        case("UTF-8 overlong", b"\xc0\xaf", b"a\n")
        case("NUL old", b"a\0b", b"a\n")
        case("NUL new", b"a\n", b"a\0b")

        outside = base / "outside.txt"
        outside.write_bytes(b"outside\n")
        error("missing old", run_all(root, "missing", "new.txt"), 1)
        error("absolute outside", run_all(root, str(outside), "new.txt"), 3)
        error(" traversal outside".strip(), run_all(root, "../outside.txt", "new.txt"), 3)
        (root / "directory").mkdir()
        error("directory input", run_all(root, "directory", "new.txt"), 2)
        os.mkfifo(root / "fifo")
        error("nonregular input", run_all(root, "fifo", "new.txt"), 2)
        os.symlink(outside, root / "final-link")
        error("final symlink", run_all(root, "final-link", "new.txt"), 3)
        os.symlink(base, root / "parent-link")
        error("parent symlink escape", run_all(root, "parent-link/outside.txt", "new.txt"), 3)
        prefix_root = base / "ws"
        prefix_root.mkdir()
        (prefix_root / "new.txt").write_bytes(b"a\n")
        sibling = base / "ws-secret"
        sibling.mkdir()
        (sibling / "old.txt").write_bytes(b"secret\n")
        error("workspace prefix sibling", run_all(prefix_root, "../ws-secret/old.txt", "new.txt"), 3)
        error("relative workspace", run_all(Path("relative"), "old.txt", "new.txt"), 2)

        (root / "actual").mkdir()
        (root / "actual" / "inside.txt").write_bytes(b"a\n")
        os.symlink(root / "actual", root / "inside-link")
        (root / "new.txt").write_bytes(b"b\n")
        internal_results = run_all(root, "inside-link/inside.txt", "new.txt")
        success("internal parent symlink", internal_results, expected(b"a\n", b"b\n"))

        (root / "old.txt").write_bytes(b"a\n")
        (root / "new.txt").write_bytes(b"b\n")
        error("permission required", run_all(root, "old.txt", "new.txt", permitted=False), 3)
        for value in ("0", "60001", "18446744073709551615", "abc"):
            error(f"invalid timeout {value}", run_all(root, "old.txt", "new.txt", ("--timeout-ms", value)), 2)
        error("invalid backend", run_all(root, "old.txt", "new.txt", ("--backend", "bad")), 2)
        error("unknown argument", run_all(root, "old.txt", "new.txt", ("--bogus",)), 2)
        error("missing file non-json", run_all(root, "missing", "new.txt", json_flag=False), 1, False)
        error("invalid timeout non-json", run_all(root, "old.txt", "new.txt", ("--timeout-ms", "0"), json_flag=False), 2, False)

        (root / "locked.txt").write_bytes(b"a\n")
        (root / "locked.txt").chmod(0)
        try:
            error("unreadable input", run_all(root, "locked.txt", "new.txt"), 3)
        finally:
            (root / "locked.txt").chmod(0o600)

        old_timeout = "".join(f"old-{index}\n" for index in range(999)).encode()
        new_timeout = "".join(f"new-{index}\n" for index in range(999)).encode()
        (root / "old.txt").write_bytes(old_timeout)
        (root / "new.txt").write_bytes(new_timeout)
        error("actual deadline", run_all(root, "old.txt", "new.txt", ("--timeout-ms", "1")), 4)

    report = {"harness": str(harness), "diff": str(diff), "paths": list(PATHS),
              "records": records, "passed": sum(item["ok"] for item in records),
              "total": len(records), "commands": command_count, "ok": not failures}
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, indent=2, sort_keys=True, ensure_ascii=False) + "\n")
    print(f"{report['passed']}/{report['total']} diff conformance cases passed; {command_count} commands")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
