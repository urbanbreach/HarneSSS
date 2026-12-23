#!/usr/bin/env python3
"""Seeded differential sweeps for JSON numbers, parsers, and path filters."""
import argparse
import itertools
import json
import os
from pathlib import Path
import random
import subprocess
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
import json_conformance as contract


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--native", type=Path, default=Path("./harness-json"))
    parser.add_argument("--jq", type=Path, default=Path("./harness-json-jq"))
    parser.add_argument("--numbers", type=int, default=6000)
    parser.add_argument("--parser-cases", type=int, default=600)
    parser.add_argument("--unicode-cases", type=int, default=2000)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    native, jq = args.native.resolve(), args.jq.resolve()
    mismatches = []
    report = {"native": str(native), "jq": str(jq), "seed": 12345,
              "number_cases": 0, "number_accepted": 0, "number_batches": 0,
              "parser_cases": 0, "parser_accepted": 0, "filter_cases": 0,
              "unicode_cases": 0, "mismatches": mismatches}

    def invoke(root, path, backend, filter_text="."):
        binary = native if backend == "native" else jq
        return subprocess.run([str(binary), "--workspace", str(root), "--file", path.name,
                               "--filter", filter_text, "--backend", backend, "--yes", "--json"],
                              capture_output=True, timeout=30)

    def compare(root, path, filter_text=".", expected=None):
        results = [invoke(root, path, backend, filter_text) for backend in ("native", "jq")]
        same = (results[0].returncode, results[0].stdout, results[0].stderr) == \
               (results[1].returncode, results[1].stdout, results[1].stderr)
        independent = True
        if expected is not None:
            independent = all(result.returncode == 0 and result.stdout == expected and not result.stderr
                              for result in results)
        if not same or not independent:
            mismatches.append({"file": path.name, "filter": filter_text,
                               "results": [{"code": result.returncode,
                                            "stdout": result.stdout[:300].decode("utf-8", errors="replace"),
                                            "stderr": result.stderr[:300].decode("utf-8", errors="replace")}
                                           for result in results]})
        return results

    with tempfile.TemporaryDirectory(prefix="harness-json-sweep-") as temporary:
        root = Path(temporary)
        random.seed(12345)
        values = set()
        for sign in ("", "-"):
            for n in range(15):
                for tail in ("1", "9", "10", "1000", "0000001", "9999999"):
                    values.add(sign + "0." + "0" * n + tail)
                values.add(sign + "0." + "0" * n)
        for n in range(1, 80):
            values.update(("9" * n, "1." + "2" * n, "0." + "0" * 5 + "1" + "0" * n))
        while len(values) < args.numbers:
            sign = random.choice(("", "-"))
            integer = "0" if random.random() < .35 else str(random.randrange(1, 10 ** random.randrange(1, 30)))
            fraction = "".join(random.choice("0123456789") for _ in range(random.randrange(1, 100)))
            value = sign + integer + "." + fraction
            if contract.valid_number(value):
                values.add(value)
            if random.random() < .2:
                integer_value = sign + str(random.randrange(0, 10 ** random.randrange(1, 100)))
                if contract.valid_number(integer_value):
                    values.add(integer_value)
        report["number_candidates"] = len(values)
        values = sorted(value for value in values if contract.valid_number(value))[:args.numbers]
        for start in range(0, len(values), 100):
            chunk = values[start:start + 100]
            source = "[" + ",".join(chunk) + "]"
            path = root / f"numbers-{start}.json"
            path.write_text(source)
            results = compare(root, path, expected=contract.expected(source))
            report["number_batches"] += 1
            report["number_cases"] += len(chunk)
            report["number_accepted"] += len(chunk) if results[0].returncode == 0 else 0

        random.seed(999)
        alphabet = ["a", "Z", "0", " ", "\n", "\t", '"', "\\", "/", "é", "𐀀", "\u2028", "\x00", "\x01"]
        escapes = ['\\"', "\\\\", "\\/", "\\b", "\\f", "\\n", "\\r", "\\t", "\\u0000", "\\u0001",
                   "\\uD800", "\\uDBFF", "\\uDC00", "\\uDFFF", "\\uD800\\uDC00", "\\uD800x",
                   "\\u12", "\\uZZZZ", "\\x20", "\\"]
        tokens = alphabet + escapes
        for index in range(args.parser_cases):
            if index < args.parser_cases // 2:
                source = '"' + "".join(random.choice(tokens) for _ in range(random.randrange(15))) + '"'
            elif index < args.parser_cases * 3 // 4:
                source = random.choice(["{", "[", '{"a":', "[1,", '{"a":1,', '{"a":1,"a":2}',
                                        "true", "null", "0", "1.2", "1e2"]) + "".join(
                    random.choice(tokens) for _ in range(random.randrange(8)))
            else:
                source = "".join(random.choice(tokens + list("{}[],:")) for _ in range(random.randrange(35)))
            data = source.encode("utf-8", "surrogatepass") + (b"\xff" if index % 17 == 0 else b"")
            path = root / f"parser-{index}.json"
            path.write_bytes(data)
            results = compare(root, path)
            report["parser_cases"] += 1
            report["parser_accepted"] += int(results[0].returncode == 0)

        documents = ["null", "true", "1", '"x"', "[]", "[1]", "[null]", "{}", '{"a":1}',
                     '{"a":null}', '{"a":[]}', '{"a":{}}', '{"a":[null]}']
        filters = [".", ".a", ".[0]", ".a[0]", ".a.b", ".[0].a", ".[0][0]", ".a[0].b",
                   ".missing[0].x", ".a[2]"]
        for index, (document, filter_text) in enumerate(itertools.product(documents, filters)):
            path = root / f"filter-{index}.json"
            path.write_text(document)
            try:
                expected = contract.expected(document, filter_text)
            except (contract.Invalid, json.JSONDecodeError):
                expected = None
                results = compare(root, path, filter_text)
                if any(result.returncode != 2 for result in results):
                    mismatches.append({"file": path.name, "filter": filter_text,
                                       "detail": "independent invalid filter/container was accepted"})
            else:
                results = compare(root, path, filter_text, expected)
            report["filter_cases"] += 1

        random.seed(777)
        codepoints = list(range(256)) + [0x2028, 0x2029, 0xFEFF, 0xFFFF, 0x10000, 0x10FFFF]
        while len(codepoints) < args.unicode_cases:
            point = random.randrange(0x110000)
            if not 0xD800 <= point <= 0xDFFF:
                codepoints.append(point)
        codepoints = codepoints[:args.unicode_cases]
        for start in range(0, len(codepoints), 200):
            chunk = codepoints[start:start + 200]
            strings = [chr(point) for point in chunk]
            source = json.dumps(strings, ensure_ascii=False, separators=(",", ":"))
            path = root / f"unicode-strings-{start}.json"
            path.write_text(source, encoding="utf-8")
            compare(root, path, expected=contract.expected(source))
            report["unicode_cases"] += len(chunk)
            keys = {chr(point): index for index, point in enumerate(chunk)}
            source = json.dumps(keys, ensure_ascii=False, separators=(",", ":"))
            path = root / f"unicode-keys-{start}.json"
            path.write_text(source, encoding="utf-8")
            compare(root, path, expected=contract.expected(source))
            report["unicode_cases"] += len(chunk)

    report["ok"] = not mismatches
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, indent=2, sort_keys=True, ensure_ascii=False) + "\n")
    print(json.dumps({key: value for key, value in report.items() if key != "mismatches"}, sort_keys=True))
    print(f"mismatches={len(mismatches)}")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
