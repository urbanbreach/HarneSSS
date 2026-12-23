#!/usr/bin/env python3
"""Independent and differential conformance for the portable JSON backends."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

PATHS = ("native-direct", "jq-direct", "native-delegated", "jq-delegated")
MAX_INPUT = 1024 * 1024
MAX_OUTPUT = 1024 * 1024
NUMBER = re.compile(r"-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?\Z")


class Number(str):
    pass


class Invalid(Exception):
    pass


def object_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise Invalid("duplicate key")
        result[key] = value
    return result


def valid_number(text):
    if not NUMBER.fullmatch(text) or len(text) > 4096 or sum("0" <= char <= "9" for char in text) > 128 or "e" in text.lower():
        return False
    unsigned = text[1:] if text.startswith("-") else text
    integer, dot, fraction = unsigned.partition(".")
    if not dot:
        return True
    if integer != "0":
        return True
    nonzero = next((i for i, char in enumerate(fraction) if char != "0"), None)
    if nonzero is None:
        return len(fraction) <= 6
    return nonzero < 6


def validate(value, depth=0):
    if depth > 128:
        raise Invalid("depth")
    if isinstance(value, Number):
        if not valid_number(value):
            raise Invalid("number")
    elif isinstance(value, str):
        if any(0xD800 <= ord(char) <= 0xDFFF for char in value):
            raise Invalid("surrogate")
    elif isinstance(value, list):
        for item in value:
            validate(item, depth + 1)
    elif isinstance(value, dict):
        for key, item in value.items():
            validate(key, depth + 1)
            validate(item, depth + 1)
    elif value is None or isinstance(value, bool):
        pass
    else:
        raise Invalid("value")


def parse(source):
    if isinstance(source, bytes):
        if len(source) > MAX_INPUT:
            raise Invalid("input size")
        source = source.decode("utf-8")
    value = json.loads(source, parse_int=Number, parse_float=Number,
                       parse_constant=lambda value: (_ for _ in ()).throw(Invalid("constant")),
                       object_pairs_hook=object_pairs)
    validate(value)
    return value


def canonical(value):
    if isinstance(value, Number):
        return str(value)
    if value is None:
        return "null"
    if value is True:
        return "true"
    if value is False:
        return "false"
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False, separators=(",", ":")).replace("\x7f", "\\u007f")
    if isinstance(value, list):
        return "[" + ",".join(canonical(item) for item in value) + "]"
    if isinstance(value, dict):
        keys = sorted(value, key=lambda key: key.encode("utf-8"))
        return "{" + ",".join(canonical(key) + ":" + canonical(value[key]) for key in keys) + "}"
    raise Invalid("value")


def filter_segments(text):
    if not text.startswith("."):
        raise Invalid("filter")
    segments = []
    index = 1
    while index < len(text):
        if text[index] == "." and index > 1:
            index += 1
            start = index
            if index >= len(text) or not (text[index].isascii() and (text[index].isalpha() or text[index] == "_")):
                raise Invalid("filter")
            index += 1
            while index < len(text) and text[index].isascii() and (text[index].isalnum() or text[index] == "_"):
                index += 1
            segments.append(("field", text[start:index]))
        elif text[index] == "[":
            end = text.find("]", index + 1)
            if end < 0:
                raise Invalid("filter")
            digits = text[index + 1:end]
            if not digits or not digits.isascii() or not digits.isdigit() or (len(digits) > 1 and digits[0] == "0"):
                raise Invalid("filter")
            number = int(digits)
            if number > 2**64 - 1:
                raise Invalid("filter index")
            segments.append(("index", number))
            index = end + 1
        elif index == 1 and text[index].isascii() and (text[index].isalpha() or text[index] == "_"):
            start = index
            index += 1
            while index < len(text) and text[index].isascii() and (text[index].isalnum() or text[index] == "_"):
                index += 1
            segments.append(("field", text[start:index]))
        else:
            raise Invalid("filter")
        if len(segments) > 64 or len(text) > 4096:
            raise Invalid("filter")
    return segments


def apply_filter(value, text):
    current = value
    for kind, operand in filter_segments(text):
        if current is None:
            continue
        if kind == "field":
            if not isinstance(current, dict):
                raise Invalid("field container")
            current = current.get(operand)
        else:
            if not isinstance(current, list):
                raise Invalid("index container")
            current = current[operand] if operand < len(current) else None
    return current


def expected(source, filter_text="."):
    return (canonical(apply_filter(parse(source), filter_text)) + "\n").encode("utf-8")


def invoke(harness, native, jq, workspace, filename, backend, path, filter_text=".", extra=(), env=None,
           permitted=True, timeout=20):
    direct = path.endswith("-direct")
    binary = (native if backend == "native" else jq) if direct else harness
    command = [str(binary)]
    if not direct:
        command.append("json")
    command += ["--workspace", str(workspace), "--file", str(filename), "--filter", filter_text,
                "--backend", backend, "--json"]
    if permitted:
        command.append("--yes")
    command += list(extra)
    completed = subprocess.run(command, capture_output=True, env=env, timeout=timeout)
    try:
        payload = json.loads(completed.stdout) if completed.stdout else None
    except (UnicodeDecodeError, json.JSONDecodeError):
        payload = {"invalid_stdout": completed.stdout.decode("utf-8", errors="replace")}
    return {"code": completed.returncode, "stdout": completed.stdout, "stderr": completed.stderr,
            "payload": payload, "command": command,
            "sha256": hashlib.sha256(completed.stdout).hexdigest()}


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
    parser.add_argument("--native", type=Path, default=Path("./harness-json"))
    parser.add_argument("--jq", type=Path, default=Path("./harness-json-jq"))
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    harness, native, jq = args.harness.resolve(), args.native.resolve(), args.jq.resolve()
    records = []
    failures = []

    def clean_env():
        env = os.environ.copy()
        for key in ("HARNESS_JSON_NATIVE", "HARNESS_JSON_JQ", "HARNESS_JSON_DELEGATING", "HARNESS_JSON_CORE"):
            env.pop(key, None)
        env["LANG"] = "C.UTF-8"
        env["LC_ALL"] = "C.UTF-8"
        return env

    def run_all(workspace, filename, filter_text=".", backend=None, extra=(), permitted=True, env=None):
        selected = PATHS if backend is None else tuple(path for path in PATHS if path.startswith(backend + "-"))
        results = {}
        for path in selected:
            backend_name = "native" if path.startswith("native-") else "jq"
            path_env = (env or clean_env()).copy()
            if path == "jq-delegated":
                path_env["HARNESS_JSON_JQ"] = str(jq)
            results[path] = invoke(harness, native, jq, workspace, filename, backend_name, path,
                                   filter_text, extra, path_env, permitted)
        return results

    def record(name, results, ok, detail=None):
        item = {"case": name, "ok": bool(ok), "results": {path: evidence(result) for path, result in results.items()}}
        if detail is not None:
            item["detail"] = detail
        records.append(item)
        print(f"{'ok' if item['ok'] else 'FAIL'}: {name}")
        if not item["ok"]:
            failures.append(item)

    def success(name, results, expected_bytes):
        good = all(result["code"] == 0 and result["stdout"] == expected_bytes and not result["stderr"]
                   for result in results.values())
        good &= len({result["stdout"] for result in results.values()}) == 1
        detail = None if good else {path: evidence(result) for path, result in results.items()}
        record(name, results, good, detail)

    def error(name, results, code=2, same=True):
        good = all(result["code"] == code and isinstance(result["payload"], dict) and "error" in result["payload"]
                   for result in results.values())
        if same:
            good &= len({(result["code"], result["stdout"]) for result in results.values()}) == 1
        detail = None if good else {path: evidence(result) for path, result in results.items()}
        record(name, results, good, detail)

    with tempfile.TemporaryDirectory(prefix="harness json conformance ") as temporary:
        base = Path(temporary)
        root = base / "workspace with spaces"
        root.mkdir()
        outside = base / "outside.json"
        outside.write_text('{"secret":true}')
        basic_source = '{"z":[{"b":2,"a":1}],"a":"é\\u0001\\u2028","n":1.2300,"small":0.000001,"users":[{"name":"Ada","tags":["x",{"b":1,"a":2}]}],"nil":null}'
        (root / "basic.json").write_text(basic_source, encoding="utf-8")
        basic_expected = expected(basic_source)
        success("identity canonical bytes", run_all(root, "basic.json"), basic_expected)
        for filter_text in (".", ".z[0].a", ".users[0].name", ".users[0].tags[1]", ".users[4].name",
                            ".missing[0]", ".nil.anything", ".a"):
            success(f"filter {filter_text}", run_all(root, "basic.json", filter_text), expected(basic_source, filter_text))
        for filter_text in (".z.field", ".a[0]", ".users[0].name[0]"):
            error(f"wrong filter container {filter_text}", run_all(root, "basic.json", filter_text))

        valid = {
            "null": "null", "true": "true", "false": "false", "zero": "0", "negative-zero": "-0",
            "integer": "9007199254740993", "huge-integer": "999999999999999999999999",
            "decimal": "1.2300", "negative-decimal": "-0.5", "small": "0.000001",
            "small-trailing": "0.0000010", "zero-fraction": "0.000000", "string": '"é\\u0000\\n\\u2028"',
            "pair": '"\\uD800\\uDC00"', "array": '[1,{"b":2,"a":1}]',
            "keys": '{"b":1,"a":2,"á":3,"a\\u0000":4}',
            "del": '"\x7f"', "del-key": '{"\x7f":1}',
            "non-bmp-keys": '{"𐀀":1,"":2,"a":3}',
        }
        for name, source in valid.items():
            (root / f"{name}.json").write_text(source, encoding="utf-8")
            success(f"valid {name}", run_all(root, f"{name}.json"), expected(source))

        for name, source in (("digits-128", "9" * 128), ("decimal-digits-128", "1." + "2" * 127)):
            (root / f"{name}.json").write_text(source)
            success(name, run_all(root, f"{name}.json"), expected(source))
        for name, source in (("digits-129", "9" * 129), ("decimal-digits-129", "1." + "2" * 128)):
            (root / f"{name}.json").write_text(source)
            try:
                parse(source)
            except Invalid:
                pass
            else:
                raise SystemExit(f"independent parser accepted {name}")
            error(name, run_all(root, f"{name}.json"))

        (root / "index.json").write_text("[1]")
        max_index = ".[18446744073709551615]"
        success("u64 max filter index", run_all(root, "index.json", max_index), b"null\n")
        overflow_index = ".[18446744073709551616]"
        try:
            filter_segments(overflow_index)
        except Invalid:
            pass
        else:
            raise SystemExit("independent parser accepted overflowing filter index")
        error("overflowing filter index", run_all(root, "index.json", overflow_index))

        invalid = {
            "empty": b"", "leading-zero": b"01", "trailing-decimal": b"1.", "exponent": b"1e2",
            "tiny": b"0.0000001", "zero-seven": b"0.0000000", "duplicate": b'{"a":1,"a":2}',
            "nested-duplicate": b'{"a":[{"b":1,"b":2}]}', "nested-exponent": b'{"a":1e2}',
            "trailing": b"true false", "array-trailing": b"[1,]", "high-surrogate": b'"\\uD800"',
            "low-surrogate": b'"\\uDC00"', "bad-pair": b'"\\uD800\\uD800"', "invalid-utf8": b'"\xff"',
            "raw-surrogate-utf8": b'"\xed\xa0\x80"', "single-quotes": b"'x'",
            "nan": b"NaN", "infinity": b"Infinity", "negative-infinity": b"-Infinity",
        }
        for name, source in invalid.items():
            (root / f"invalid-{name}.json").write_bytes(source)
            try:
                parse(source)
            except (Invalid, UnicodeDecodeError, json.JSONDecodeError):
                pass
            else:
                raise SystemExit(f"independent parser unexpectedly accepted {name}")
            error(f"invalid {name}", run_all(root, f"invalid-{name}.json"))

        for depth in (0, 1, 128, 129):
            source = ("[" * depth + "0" + "]" * depth).encode()
            name = f"depth-{depth}.json"
            (root / name).write_bytes(source)
            if depth <= 128:
                success(f"depth {depth}", run_all(root, name), expected(source))
            else:
                error(f"depth {depth}", run_all(root, name))

        exact_input = b'{"a":1}' + b" " * (MAX_INPUT - len(b'{"a":1}'))
        (root / "exact-input.json").write_bytes(exact_input)
        success("exact input boundary", run_all(root, "exact-input.json"), b'{"a":1}\n')
        (root / "over-input.json").write_bytes(exact_input + b" ")
        error("over input boundary", run_all(root, "over-input.json"))
        exact_output_source = '"' + "x" * (MAX_OUTPUT - 3) + '"'
        (root / "exact-output.json").write_text(exact_output_source)
        success("exact output boundary", run_all(root, "exact-output.json"), expected(exact_output_source))
        over_output_source = '"' + "x" * (MAX_OUTPUT - 2) + '"'
        (root / "over-output.json").write_text(over_output_source)
        error("over output boundary", run_all(root, "over-output.json"))

        for filter_text in (".users[-1]", ".users[01]", ".users..name", ".users[*]", ".users[0] | .name", "..users", ".9bad"):
            try:
                filter_segments(filter_text)
            except Invalid:
                pass
            else:
                raise SystemExit(f"independent parser unexpectedly accepted filter {filter_text}")
            error(f"invalid filter {filter_text}", run_all(root, "basic.json", filter_text))
        error("permission required", run_all(root, "basic.json", permitted=False), 3)
        error("outside workspace", run_all(root, str(outside)), 3)
        error("missing file", run_all(root, "missing.json"), 1)
        os.symlink(outside, root / "escape.json")
        error("symlink escape", run_all(root, "escape.json"), 3)
        os.symlink(root / "basic.json", root / "final-link.json")
        error("final component symlink", run_all(root, "final-link.json"), 3)
        error("zero timeout", run_all(root, "basic.json", extra=("--timeout-ms", "0")))
        error("excess timeout", run_all(root, "basic.json", extra=("--timeout-ms", "60001")))
        error("u64 max timeout is rejected without overflow", run_all(root, "basic.json", extra=("--timeout-ms", "18446744073709551615")))
        error("JSON usage error uses envelope", run_all(root, ""))

        prefix_root = base / "ws"
        prefix_root.mkdir()
        (prefix_root / "input.json").write_text("{}")
        sibling = base / "ws-secret"
        sibling.mkdir()
        (sibling / "f.json").write_text('{"secret":true}')
        error("workspace prefix sibling is confined", run_all(prefix_root, "../ws-secret/f.json"), 3)

        # A seeded sample catches lexical number and Unicode regressions without
        # relying on either backend's notion of canonical form.
        import random
        random.seed(19)
        for index in range(40):
            if index % 2:
                source = str(random.randrange(-10**24, 10**24))
            else:
                source = str(random.randrange(0, 10**8)) + "." + "".join(random.choice("0123456789") for _ in range(random.randrange(1, 18)))
            name = f"random-{index}.json"
            (root / name).write_text(source)
            try:
                wanted = expected(source)
            except Invalid:
                error(f"random rejected {index}", run_all(root, name))
            else:
                success(f"random {index}", run_all(root, name), wanted)

    report = {"harness": str(harness), "native": str(native), "jq": str(jq),
              "paths": list(PATHS), "records": records,
              "passed": sum(item["ok"] for item in records), "total": len(records),
              "ok": not failures}
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, indent=2, sort_keys=True, ensure_ascii=False) + "\n")
    print(f"{report['passed']}/{report['total']} JSON conformance cases passed")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
