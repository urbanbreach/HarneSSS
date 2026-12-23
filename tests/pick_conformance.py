#!/usr/bin/env python3
import argparse
import json
import os
from pathlib import Path
import subprocess
import tempfile

PATHS = ("native-direct", "fzf-direct", "native-delegated", "fzf-delegated")


def fold_text(text, folding):
    if not folding:
        return text
    out = []
    for char in text:
        folded = char.casefold()
        if len(folded) == 1:
            out.append(folded)
            continue
        lower = char.lower()
        # Single-scalar lowercase covers simple mappings whose full folding is
        # multi-scalar (for example U+1F88 -> U+1F80). Multi-scalar lower and
        # full mappings have no C/S simple mapping and remain unchanged.
        out.append(lower if len(lower) == 1 else char)
    return "".join(out)


def folding_for(query, case):
    if case == "sensitive":
        return False
    if case == "insensitive":
        return True
    return not any(c.lower() != c and c.upper() == c for c in query)


def matches(candidates, query, case, exact):
    folding = folding_for(query, case)
    needle = fold_text(query, folding)
    if not needle:
        return list(range(len(candidates)))
    selected = []
    for index, candidate in enumerate(candidates):
        haystack = fold_text(candidate, folding)
        if exact:
            hit = needle in haystack
        else:
            at = 0
            hit = True
            for char in needle:
                while at < len(haystack) and haystack[at] != char:
                    at += 1
                if at == len(haystack):
                    hit = False
                    break
                at += 1
        if hit:
            selected.append(index)
    return selected


def canonical(candidates, indices, limit):
    selected = indices[:limit]
    payload = {
        "items": [{"index": i, "text": candidates[i]} for i in selected],
        "truncated": len(indices) > len(selected),
    }
    # Dict insertion order is the canonical key order. Blood additionally
    # normalizes DEL, which Python leaves literal with ensure_ascii=False.
    text = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    return (text.replace("\x7f", "\\u007f") + "\n").encode()


def success(candidates, query="", case="smart", exact=False, limit=32, json_mode=True):
    indices = matches(candidates, query, case, exact)
    # Success is canonical JSON with or without --json; the flag selects error envelopes.
    return 0, canonical(candidates, indices, limit), b""


def error(code, kind, json_mode=True):
    if json_mode:
        return code, json.dumps({"error": {"kind": kind}}, separators=(",", ":")).encode() + b"\n", b""
    return code, b"", kind.encode() + b"\n"


class Suite:
    def __init__(self, args):
        self.args = args
        self.records = []
        self.env = {k: v for k, v in os.environ.items() if not k.startswith("HARNESS_PICK_")}
        self.env["LC_ALL"] = "C.UTF-8"

    def command(self, path, root, options):
        binary = {
            "native-direct": self.args.native,
            "fzf-direct": self.args.fzf,
            "native-delegated": self.args.harness,
            "fzf-delegated": self.args.harness,
        }[path]
        cmd = [str(binary.resolve())]
        if path.endswith("delegated"):
            cmd.append("pick")
        backend = options.get("backend", "fzf" if path.startswith("fzf") else "native")
        cmd += ["--workspace", str(options.get("workspace", root)), "--file", options.get("file", "items")]
        if "query" in options:
            cmd += ["--query", options["query"]]
        cmd += ["--backend", backend, "--case", options.get("case", "smart")]
        if options.get("exact"):
            cmd.append("--exact")
        cmd += ["--limit", str(options.get("limit", 32)), "--timeout-ms", str(options.get("timeout", 30000))]
        if options.get("permitted", True):
            cmd.append("--yes")
        if options.get("json", True):
            cmd.append("--json")
        cmd += options.get("extra", [])
        return cmd

    def run(self, name, root, options, expected, paths=PATHS):
        for path in paths:
            cmd = self.command(path, root, options)
            proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=self.env, timeout=20)
            actual = (proc.returncode, proc.stdout, proc.stderr)
            if actual != expected:
                raise AssertionError(f"{name} / {path}\ncmd={cmd!r}\nexpected={expected!r}\nactual={actual!r}")
            self.records.append({"name": name, "path": path, "ok": True})
        print(f"ok: {name}")

    def candidates_case(self, name, candidates, expected=None, **options):
        with tempfile.TemporaryDirectory(prefix="harness pick conformance ") as tmp:
            root = Path(tmp)
            raw = options.pop("raw", b"".join(c.encode() + b"\0" for c in candidates))
            (root / "items").write_bytes(raw)
            if expected is None:
                expected = success(candidates, options.get("query", ""), options.get("case", "smart"), options.get("exact", False), options.get("limit", 32), options.get("json", True))
            self.run(name, root, options, expected)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--harness", type=Path, default=Path("./harness"))
    parser.add_argument("--native", type=Path, default=Path("./harness-pick"))
    parser.add_argument("--fzf", type=Path, default=Path("./harness-pick-fzf"))
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    s = Suite(args)

    s.candidates_case("empty candidate set", [], query="")
    s.candidates_case("empty query preserves input order", ["alpha", "beta", "gamma"], query="")
    s.candidates_case("fuzzy match set uses input order", ["alpha", "beta", "alphabet", "aa", "gamma"], query="ap")
    s.candidates_case("fuzzy subsequence includes gamma", ["alpha", "beta", "alphabet", "aa", "gamma"], query="aa")
    s.candidates_case("exact substring differs from subsequence", ["alpha", "beta", "alphabet", "aa", "gamma"], query="aa", exact=True)
    s.candidates_case("no match is success including fzf exit one", ["alpha", "beta"], query="zzz")
    s.candidates_case("limit and truncation", ["alpha", "beta", "alphabet"], query="", limit=2)
    s.candidates_case("smart lowercase folds", ["Alpha", "alpha", "beta"], query="alpha")
    s.candidates_case("smart uppercase is sensitive", ["Alpha", "alpha", "beta"], query="Alpha")
    s.candidates_case("sensitive Unicode case", ["Éclair", "éclair"], query="ÉCLAIR", case="sensitive", exact=True)
    s.candidates_case("insensitive Unicode exact", ["Éclair", "éclair"], query="ÉCLAIR", case="insensitive", exact=True)
    s.candidates_case("insensitive Kelvin simple fold", ["Kelvin", "kelvin"], query="k", case="insensitive")
    s.candidates_case("insensitive long-s simple fold", ["ſtop", "stop"], query="s", case="insensitive")
    s.candidates_case("duplicate candidates retain distinct indices", ["a", "a", "b"], query="a")
    s.candidates_case("newline candidate canonical escaping", ["line\nbreak", "other"], query="line", exact=True)
    s.candidates_case("DEL canonical escaping", ["\x7f", "x"], query="", limit=1)
    s.candidates_case("leading dash query is a value", ["--foo", "foo"], query="--")
    s.candidates_case("extended operators are literal", ["^alpha", "alpha"], query="^alpha")
    s.candidates_case("space containing fuzzy query", ["a b", "ab", "a  b"], query="a b")
    s.candidates_case("Greek extended simple fold", ["ᾈ", "ᾀ", "x"], query="ᾀ", case="insensitive", exact=True)
    s.candidates_case("Greek final sigma both directions", ["ς", "σ", "x"], query="σ", case="insensitive", exact=True)
    s.candidates_case("micro and Greek mu simple fold", ["µ", "μ", "x"], query="µ", case="insensitive", exact=True)
    s.candidates_case("long-s reverse simple fold", ["s", "ſ", "x"], query="ſ", case="insensitive", exact=True)
    s.candidates_case("Greek extended fuzzy fold", ["ᾈ", "ᾀ", "x"], query="ᾀ", case="insensitive")
    s.candidates_case("Cherokee uppercase simple fold", ["Ꭰ", "ꭰ", "x"], query="ꭰ", case="insensitive", exact=True)
    s.candidates_case("dotted capital I sensitive exact", ["İ", "i", "İx", "xİ", "x"], query="İ", case="sensitive", exact=True)
    s.candidates_case("dotted capital I insensitive fuzzy", ["İ", "i", "İax", "iax", "x"], query="İ", case="insensitive")
    s.candidates_case("ASCII query does not fold accented candidates", ["cafe", "café", "e", "éclair"], query="cafe", case="sensitive", exact=True)
    s.candidates_case("ASCII single letter remains literal", ["é", "e", "ß", "s"], query="e", case="sensitive", exact=True)
    s.candidates_case("dotted I with titlecase scalar", ["İᾈ", "İᾀ", "x"], query="İᾈ", case="sensitive", exact=True)
    s.candidates_case("quotes and backslashes", ["quote\"this", "slash\\name", "quote\"this"], query="quote", exact=True)
    s.candidates_case("carriage return and tab candidates", ["alpha\r", "beta\t", "alpha\r"], query="alpha", exact=True)
    s.candidates_case("non-BMP candidate", ["𐀀alpha", "alpha"], query="𐀀", exact=True)
    s.candidates_case("bidi candidate remains data", ["\u202ealpha", "alpha"], query="alpha", exact=True)
    s.candidates_case("newline in exact query", ["alpha\nbeta", "alphabeta"], query="alpha\n", exact=True)
    s.candidates_case("tab in exact query", ["alpha\tbeta", "alphabeta"], query="\t", exact=True)
    s.candidates_case("equals in exact query", ["a=b", "ab"], query="=", exact=True)
    s.candidates_case("empty exact query", ["a", "b"], query="", exact=True)
    s.candidates_case("success is canonical without --json", ["alpha", "beta", "alphabet"], query="ap", json=False)
    s.candidates_case("permission required", ["alpha"], permitted=False, expected=error(3, "Permission denied"))
    s.candidates_case("permission required text", ["alpha"], permitted=False, json=False, expected=error(3, "Permission denied", False))
    s.candidates_case("zero limit", ["alpha"], limit=0, expected=error(2, "Invalid argument"))
    s.candidates_case("excess limit", ["alpha"], limit=513, expected=error(2, "Invalid argument"))
    s.candidates_case("zero timeout", ["alpha"], timeout=0, expected=error(2, "Invalid argument"))
    s.candidates_case("excess timeout", ["alpha"], timeout=60001, expected=error(2, "Invalid argument"))
    s.candidates_case("invalid case", ["alpha"], case="bad", expected=error(2, "Invalid argument"))
    s.candidates_case("invalid backend", ["alpha"], backend="bad", expected=error(2, "Invalid argument"))
    s.candidates_case("missing input", [], file="missing", expected=error(1, "I/O error"))
    s.candidates_case("unterminated input", [], raw=b"alpha", expected=error(2, "Invalid argument"))
    s.candidates_case("empty record", [], raw=b"alpha\0\0", expected=error(2, "Invalid argument"))
    s.candidates_case("invalid UTF-8", [], raw=b"\xff\0", expected=error(2, "Invalid argument"))
    s.candidates_case("too many candidates", [], raw=b"x\0" * 65537, expected=error(2, "Invalid argument"))
    s.candidates_case("query too long", ["alpha"], query="a" * 4097, expected=error(2, "Invalid argument"))
    s.candidates_case("directory input", [], file=".", expected=error(2, "Invalid argument"))

    with tempfile.TemporaryDirectory(prefix="harness-pick-paths-") as tmp:
        base = Path(tmp)
        root = base / "workspace"
        root.mkdir()
        (root / "items").write_bytes(b"alpha\0")
        (base / "outside").write_bytes(b"outside\0")
        s.run("relative parent escape", root, {"file": "../outside"}, error(3, "Permission denied"))
        s.run("absolute outside escape", root, {"file": str(base / "outside")}, error(3, "Permission denied"))
        os.symlink(base / "outside", root / "link")
        s.run("final component symlink", root, {"file": "link"}, error(3, "Permission denied"))
        os.symlink(base, root / "parent")
        s.run("parent symlink escape", root, {"file": "parent/outside"}, error(3, "Permission denied"))
        s.run("relative workspace", root, {"workspace": "relative", "file": "items"}, error(2, "Invalid argument"))

    s.candidates_case("exact input boundary", [], raw=b"a" * (1024 * 1024 - 1) + b"\0", query="zzz")
    # U+023A simple-folds to the three-byte U+2C65. This valid sub-1 MiB snapshot
    # expands beyond 1 MiB in the prepared stream and must not be rejected for that.
    expanding = "Ⱥ".encode() * 524_287 + b"\0"
    assert len(expanding) == 1024 * 1024 - 1
    s.candidates_case("simple folding may expand prepared bytes", [], raw=expanding, query="zzz")
    s.candidates_case("over input boundary", [], raw=b"a" * 1024 * 1024 + b"\0", expected=error(2, "Invalid argument"))

    # Build exact 1 MiB canonical outputs independently from the encoder formula.
    fixed = len(canonical([""], [0], 1))
    count, padding = divmod(1024 * 1024 - fixed, 6)
    candidate = "\x01" * count + "a" * padding
    assert len(canonical([candidate], [0], 1)) == 1024 * 1024
    s.candidates_case("exact output boundary", [candidate], query="", limit=1)
    s.candidates_case("over output boundary", [candidate + "a"], query="", limit=1, expected=error(2, "Invalid argument"))

    report = {"harness": str(args.harness), "native": str(args.native), "fzf": str(args.fzf), "ok": True,
              "passed": len(s.records), "total": len(s.records), "paths": list(PATHS), "records": s.records}
    if args.output:
        args.output.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n")
    print(f"{len(s.records)}/{len(s.records)} pick conformance checks passed")


if __name__ == "__main__":
    main()
