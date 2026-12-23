#!/usr/bin/env python3
"""Independent and differential conformance for native/fd file discovery.

Every successful case has an expectation derived from the fixture or from Python's
independent directory walk.  The four execution paths are direct native, direct
fd, core-delegated native, and core-delegated fd.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time

PATHS = ("native-direct", "fd-direct", "native-delegated", "fd-delegated")
MAX_OUTPUT = 1024 * 1024


def entry(path, kind="file"):
    return {"path": path, "kind": kind}


def encoded(payload):
    return json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8") + b"\n"


def scan_all(root, max_depth=None):
    """Independent no-ignore, no-follow inventory used only for test expectations."""
    result = []

    def visit(directory, prefix, depth):
        with os.scandir(directory) as entries:
            children = list(entries)
        for child in children:
            rel = prefix + child.name
            if child.is_symlink():
                kind = "symlink"
            elif child.is_dir(follow_symlinks=False):
                kind = "directory"
            elif child.is_file(follow_symlinks=False):
                kind = "file"
            else:
                kind = "other"
            result.append(entry(rel, kind))
            if kind == "directory" and (max_depth is None or depth < max_depth):
                visit(child.path, rel + "/", depth + 1)

    visit(root, "", 1)
    result.sort(key=lambda item: (item["path"], item["kind"]))
    return result


def invoke(harness, native, fd, workspace, pattern, backend, path, *extra, env=None,
           json_output=True, timeout=30):
    direct = path.endswith("-direct")
    binary = (native if backend == "native" else fd) if direct else harness
    command = [str(binary)]
    if not direct:
        command.append("find")
    command += ["--workspace", str(workspace), "--pattern", pattern, "--backend", backend]
    if json_output:
        command.append("--json")
    command += list(extra)
    started = time.perf_counter_ns()
    try:
        completed = subprocess.run(command, capture_output=True, env=env, timeout=timeout)
        code = completed.returncode
        stdout = completed.stdout
        stderr = completed.stderr
    except subprocess.TimeoutExpired as error:
        code = 124
        stdout = error.stdout or b""
        stderr = error.stderr or b""
    wall_ns = time.perf_counter_ns() - started
    try:
        text = stdout.decode("utf-8")
        payload = json.loads(text) if text else None
    except (UnicodeDecodeError, json.JSONDecodeError):
        payload = {"invalid_stdout": stdout.decode("utf-8", errors="replace")}
    return {"code": code, "payload": payload, "stdout": stdout, "stderr": stderr,
            "stdout_bytes": len(stdout), "stdout_sha256": hashlib.sha256(stdout).hexdigest(),
            "wall_ns": wall_ns, "command": command}


def evidence_result(result):
    payload = result["payload"]
    if isinstance(payload, dict) and isinstance(payload.get("files"), list) and len(payload["files"]) > 12:
        payload = {"file_count": len(payload["files"]), "truncated": payload.get("truncated"),
                   "first": payload["files"][0], "last": payload["files"][-1]}
    return {"code": result["code"], "payload": payload,
            "stderr": result["stderr"].decode("utf-8", errors="replace")[:1000],
            "stdout_bytes": result["stdout_bytes"], "stdout_sha256": result["stdout_sha256"],
            "wall_ns": result["wall_ns"]}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--harness", type=Path, default=Path("./harness"))
    parser.add_argument("--native", type=Path, default=Path("./harness-find"))
    parser.add_argument("--fd", type=Path, default=Path("./harness-find-fd"))
    parser.add_argument("--output", type=Path)
    parser.add_argument("--stress", action="store_true", help="include 64 MiB collection/raw fixtures")
    args = parser.parse_args()
    harness, native, fd = args.harness.resolve(), args.native.resolve(), args.fd.resolve()
    records = []
    failures = []

    def run_all(workspace, *extra, pattern="", backend=None, env=None, json_output=True, timeout=30, permitted=True):
        selected = PATHS if backend is None else tuple(p for p in PATHS if p.startswith(backend + "-"))
        flags = list(extra)
        if permitted and "--yes" not in flags:
            flags.append("--yes")
        return {path: invoke(harness, native, fd, workspace, pattern,
                             "native" if path.startswith("native-") else "fd", path,
                             *flags, env=env, json_output=json_output, timeout=timeout)
                for path in selected}

    def record(case, results, ok, detail=None):
        item = {"case": case, "ok": bool(ok), "results": {p: evidence_result(r) for p, r in results.items()}}
        if detail is not None:
            item["detail"] = detail
        records.append(item)
        print(f"{'ok' if item['ok'] else 'FAIL'}: {case}")
        if not item["ok"]:
            failures.append(item)

    def success(case, results, expected, truncated=False):
        expected_payload = {"files": expected, "truncated": truncated}
        details = {}
        good = True
        for path, result in results.items():
            good &= result["code"] == 0 and result["payload"] == expected_payload
            if result["code"] != 0 or result["payload"] != expected_payload:
                details[path] = {"code": result["code"], "payload": result["payload"],
                                 "stderr": result["stderr"].decode("utf-8", errors="replace")}
        payloads = [r["payload"] for r in results.values()]
        good &= all(payload == payloads[0] for payload in payloads[1:])
        record(case, results, good, details if details else None)

    def error(case, results, expected_code=2, usage_ok=False):
        details = {}
        good = True
        for path, result in results.items():
            code_ok = result["code"] == expected_code
            payload_ok = isinstance(result["payload"], dict) and "error" in result["payload"] and "files" not in result["payload"]
            if usage_ok and not result["stdout"]:
                payload_ok = True
            good &= code_ok and payload_ok
            if not (code_ok and payload_ok):
                details[path] = {"code": result["code"], "payload": result["payload"],
                                 "stderr": result["stderr"].decode("utf-8", errors="replace")}
        record(case, results, good, details if details else None)

    with tempfile.TemporaryDirectory(prefix="harness find conformance ") as temporary:
        base = Path(temporary)
        home = base / "isolated home"
        xdg = home / ".config"
        global_git = xdg / "git"
        global_git.mkdir(parents=True)
        (global_git / "ignore").write_text("global-secret.txt\n", encoding="utf-8")
        env = os.environ.copy()
        env.update({"HOME": str(home), "XDG_CONFIG_HOME": str(xdg), "GIT_CONFIG_NOSYSTEM": "1",
                    "LANG": "C.UTF-8", "LC_ALL": "C.UTF-8"})
        env.pop("HARNESS_FIND_DELEGATING", None)
        env.pop("HARNESS_FIND_NATIVE", None)
        env.pop("HARNESS_FIND_FD", None)

        root = base / "workspace with spaces"
        root.mkdir()
        (root / ".git" / "info").mkdir(parents=True)
        (root / ".git" / "HEAD").write_text("ref: refs/heads/main\n")
        (root / ".git" / "config").write_text("[core]\n")
        (root / ".git" / "info" / "exclude").write_text("exclude-me.txt\n")
        (root / "dir" / "sub").mkdir(parents=True)
        (root / ".hidden-dir").mkdir()
        (root / "empty-dir").mkdir()
        (root / "ignored-dir").mkdir()
        outside = base / "outside"
        outside.mkdir()
        (outside / "escape.txt").write_text("outside\n")
        files = {
            "a.txt": "a\n", "A.TXT": "A\n", "dir/b.txt": "b\n", "dir/sub/c.md": "c\n",
            "colon:name.txt": "colon\n", "unicode-é.txt": "unicode\n", "line\nbreak.txt": "newline\n",
            ".hidden.txt": "hidden\n", ".hidden-dir/secret.txt": "secret\n",
            "ignored.txt": "ignored\n", "gitignored.txt": "gitignored\n", "fdignored.txt": "fdignored\n",
            "global-secret.txt": "global\n", "parent-ignored.txt": "parent\n", "exclude-me.txt": "exclude\n",
            "ignored-dir/inside.txt": "inside\n", "-foo": "dash\n", "foo12": "foo12\n",
            "alpha.txt": "alpha\n", "Alpha.txt": "Alpha\n",
        }
        for name, content in files.items():
            path = root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8")
        (root / ".gitignore").write_text("gitignored.txt\nignored-dir/\n")
        (root / ".ignore").write_text("ignored.txt\n")
        (root / ".fdignore").write_text("fdignored.txt\n")
        (base / ".gitignore").write_text("parent-ignored.txt\n")
        os.symlink(root / "a.txt", root / "link-file")
        os.symlink(root / "dir", root / "link-dir")
        os.symlink(outside, root / "escape-dir")
        os.mkfifo(root / "pipe")
        sock = socket.socket(socket.AF_UNIX)
        sock.bind(str(root / "socket"))
        sock.close()

        all_entries = scan_all(root)
        ignored = {"ignored.txt", "gitignored.txt", "fdignored.txt", "global-secret.txt",
                   "exclude-me.txt", "ignored-dir", "ignored-dir/inside.txt"}

        def visible(items, hidden=False, no_ignore=False):
            answer = []
            for item in items:
                path = item["path"]
                components = path.split("/")
                if not hidden and any(component.startswith(".") for component in components):
                    continue
                if not no_ignore and (path in ignored or any(part in ignored for part in components)):
                    continue
                answer.append(item)
            return answer

        success("default traversal, ignores, kinds, and global ordering", run_all(root, env=env), visible(all_entries))
        success("hidden traversal still honors ignores", run_all(root, "--hidden", env=env), visible(all_entries, hidden=True))
        success("no-ignore retains hidden filtering", run_all(root, "--no-ignore", env=env), visible(all_entries, no_ignore=True))
        success("hidden no-ignore inventory", run_all(root, "--hidden", "--no-ignore", env=env), all_entries)
        for depth in (0, 1, 2, 3):
            expected = [item for item in all_entries if item["path"].count("/") + 1 <= depth]
            success(f"maximum depth {depth}", run_all(root, "--hidden", "--no-ignore", "--max-depth", str(depth), env=env), expected)
        for kind, flag in (("file", "f"), ("directory", "d"), ("symlink", "l")):
            expected = [item for item in all_entries if item["kind"] == kind]
            success(f"type filter {kind}", run_all(root, "--hidden", "--no-ignore", "--type", flag, env=env), expected)

        empty = base / "empty workspace"
        empty.mkdir()
        success("empty workspace", run_all(empty, env=env), [])

        pattern_root = base / "pattern workspace"
        pattern_root.mkdir()
        for name in ("a.txt", "A.TXT", "alpha.txt", "Alpha.txt", "foo", "foo12", "foobar", "-foo",
                     "case.txt", "Case.txt", "CASE.md", "other.txt", "é.txt", "a1.txt", "ab.txt", "a*.txt"):
            (pattern_root / name).write_text("x")
        pattern_cases = [
            ("regex anchors", "^a\\.txt$", "--regex", ["a.txt"]),
            ("regex repetition", "foo[0-9]+", "--regex", ["foo12"]),
            ("regex alternation", "^(foo|alpha)$", "--regex", ["foo"]),
            ("glob whole basename", "*.txt", "--glob", sorted(p.name for p in pattern_root.iterdir() if p.name.endswith(".txt"))),
            ("glob class", "a[0-9].txt", "--glob", ["a1.txt"]),
            ("glob braces", "{foo,bar}", "--glob", ["foo"]),
            ("fixed substring", "foo", "--fixed-strings", ["-foo", "foo", "foo12", "foobar"]),
            ("leading dash pattern", "-foo", "--fixed-strings", ["-foo"]),
            ("Unicode pattern", "é", "--fixed-strings", ["é.txt"]),
        ]
        for name, pattern, kind, names in pattern_cases:
            expected = [entry(name) for name in sorted(names)]
            success(name, run_all(pattern_root, kind, "--case-sensitive", pattern=pattern, env=env), expected)
        success("empty pattern matches all", run_all(pattern_root, "--regex", pattern="", env=env),
                [entry(name) for name in sorted(p.name for p in pattern_root.iterdir())])
        case_expectations = [
            ("smart lowercase", "case", "--smart-case", ["CASE.md", "Case.txt", "case.txt"]),
            ("smart uppercase", "Case", "--smart-case", ["Case.txt"]),
            ("explicit insensitive", "CASE", "--ignore-case", ["CASE.md", "Case.txt", "case.txt"]),
            ("explicit sensitive", "case", "--case-sensitive", ["case.txt"]),
        ]
        for name, pattern, mode, names in case_expectations:
            success(name, run_all(pattern_root, "--fixed-strings", mode, pattern=pattern, env=env),
                    [entry(name) for name in sorted(names)])
        success("inline regex case flag", run_all(pattern_root, "--regex", "--case-sensitive", pattern="(?i)alpha", env=env),
                [entry("Alpha.txt"), entry("alpha.txt")])

        unicode_root = base / "unicode case workspace"
        unicode_root.mkdir()
        for name in ("é", "É", "é.txt", "É.txt", "k", "K", "s", "ſ", "S", "a.txt", "ᾈ", "ᾀ"):
            (unicode_root / name).write_text("x")
        unicode_cases = [
            ("fixed smart lowercase Unicode", "é", "--fixed-strings", "--smart-case", ["É", "É.txt", "é", "é.txt"]),
            ("fixed smart uppercase Unicode", "É", "--fixed-strings", "--smart-case", ["É", "É.txt"]),
            ("fixed explicit insensitive Unicode", "É", "--fixed-strings", "--ignore-case", ["É", "É.txt", "é", "é.txt"]),
            ("fixed smart Kelvin sign", "k", "--fixed-strings", "--smart-case", ["k", "K"]),
            ("fixed smart uppercase Kelvin sign", "K", "--fixed-strings", "--smart-case", ["K"]),
            ("fixed insensitive long s", "s", "--fixed-strings", "--ignore-case", ["S", "s", "ſ"]),
            ("regex smart uppercase Unicode", "É", "--regex", "--smart-case", ["É", "É.txt"]),
            ("regex explicit insensitive Unicode", "é", "--regex", "--ignore-case", ["É", "É.txt", "é", "é.txt"]),
            ("fixed smart titlecase Greek", "ᾈ", "--fixed-strings", "--smart-case", ["ᾈ", "ᾀ"]),
            ("regex smart titlecase Greek", "ᾈ", "--regex", "--smart-case", ["ᾈ", "ᾀ"]),
            ("glob insensitive remains ASCII folded", "é", "--glob", "--ignore-case", ["é"]),
            ("glob insensitive long s remains ASCII folded", "s", "--glob", "--ignore-case", ["S", "s"]),
            ("glob smart uppercase Unicode", "É", "--glob", "--smart-case", ["É"]),
        ]
        for name, pattern, kind, mode, names in unicode_cases:
            success(name, run_all(unicode_root, kind, mode, pattern=pattern, env=env),
                    [entry(item) for item in sorted(names)])
        unicode_multi_root = base / "unicode multi-character workspace"
        unicode_multi_root.mkdir()
        for name in ("ÉK", "ÉK", "éK", "éK"):
            (unicode_multi_root / name).write_text("x")
        success("fixed insensitive multi-character Unicode folding", run_all(unicode_multi_root, "--fixed-strings", "--ignore-case", pattern="éK", env=env),
                [entry(name) for name in sorted(("ÉK", "ÉK", "éK", "éK"))])
        success("glob question mark counts bytes like host fd", run_all(unicode_root, "--glob", "--case-sensitive", pattern="?.txt", env=env),
                [entry("a.txt")])
        success("glob repeated question mark counts UTF-8 bytes", run_all(unicode_root, "--glob", "--case-sensitive", pattern="??", env=env),
                [entry(item) for item in sorted(("É", "é", "ſ"))])
        success("glob non-ASCII class matches host fd byte semantics", run_all(unicode_root, "--glob", "--case-sensitive", pattern="[é].txt", env=env), [])

        class_root = base / "class workspace"
        class_root.mkdir()
        for name in ("a", "Z", "0", "_", "-", "ab"):
            (class_root / name).write_text("x")
        success("glob separated ranges remain portable", run_all(class_root, "--glob", "--case-sensitive", pattern="[a-zA-Z0-9_]", env=env),
                [entry(name) for name in ("0", "Z", "_", "a")])
        success("glob brace expansion upper portable bound", run_all(class_root, "--glob", "--case-sensitive", pattern="{a,b,c,d,e,f,g,h}", env=env),
                [entry("a")])
        literal_root = base / "regex literal workspace"
        literal_root.mkdir()
        for name in ("!", "(", "?", "<", "(?!"):
            (literal_root / name).write_text("x")
        success("regex class is not mistaken for lookaround", run_all(literal_root, "--regex", "--case-sensitive", pattern="[(?!]", env=env),
                [entry(name) for name in ("!", "(", "(?!", "?")])
        success("escaped regex literal is not mistaken for lookaround", run_all(literal_root, "--regex", "--case-sensitive", pattern="\\(\\?!", env=env),
                [entry("(?!")])
        crlf_root = base / "regex CRLF workspace"
        crlf_root.mkdir()
        for name in ("a", "\r", "\n", "a\rb", "a\nb"):
            (crlf_root / name).write_text("x")
        for pattern in ("(?R).", "(?R)^.$", "(?iR)."):
            error(f"non-portable regex CRLF flag {pattern!r}", run_all(crlf_root, "--regex", "--case-sensitive", pattern=pattern, env=env), 2)
        property_root = base / "regex property workspace"
        property_root.mkdir()
        for name in ("abc", "123", "é", "!"):
            (property_root / name).write_text("x")
        success("regex Unicode property remains portable", run_all(property_root, "--regex", "--case-sensitive", pattern="\\p{L}+", env=env),
                [entry("abc"), entry("é")])
        for pattern in ("[", "(?!a)", "(?<!a)b", "\\p{^L}+"):
            error(f"invalid or unsupported regex {pattern!r}", run_all(pattern_root, "--regex", "--yes", pattern=pattern, env=env), 2)
        invalid_globs = ["[", "[abc", "a{b", "a}", "[z-a]", "[]", "[!]", "\\", "a\\", "a[[:alpha:]]c", "{}", "a{}b",
                         "[a-b-c]", "[a-b-d-f]", "[a-b-x]", "[a\\-c]", "[\\z-a]", "[\\a-\\z]", "[\\]]", "[\\-]",
                         "[x[:alpha:]]", "[a[:]b]", "[[:]]", "[:-[]", "[Z-[]", "{a,b,c,d,e,f,g,h,i}", "{{{{{{{{{a}}}}}}}}}",
                         "{" + ",".join(f"v{index}" for index in range(300)) + "}", "{" + "a" * 513 + "}"]
        for pattern in invalid_globs:
            error(f"invalid or non-portable glob {pattern!r}", run_all(pattern_root, "--glob", "--yes", pattern=pattern, env=env), 2)
        error("pattern containing slash", run_all(pattern_root, "--yes", pattern="a/b", env=env), 2)

        for name in ("ignored.txt", "gitignored.txt", "fdignored.txt", "global-secret.txt", "exclude-me.txt"):
            success(f"ignore excludes {name}", run_all(root, "--glob", "--case-sensitive", pattern=name, env=env), [])
            success(f"no-ignore includes {name}", run_all(root, "--glob", "--case-sensitive", "--no-ignore", pattern=name, env=env), [entry(name)])
        success("nested repository does not inherit outer ignore", run_all(root, "--glob", "--case-sensitive", pattern="parent-ignored.txt", env=env), [entry("parent-ignored.txt")])

        parent_repo = base / "parent repository"
        parent_repo.mkdir()
        (parent_repo / ".git").mkdir()
        (parent_repo / ".gitignore").write_text("parent-only.txt\n")
        child = parent_repo / "child"
        child.mkdir()
        (child / "parent-only.txt").write_text("parent")
        (child / "visible.txt").write_text("visible")
        success("parent ignore applies inside the same repository", run_all(child, "--glob", pattern="parent-only.txt", env=env), [])
        success("parent ignore is disabled by no-ignore", run_all(child, "--glob", "--no-ignore", pattern="parent-only.txt", env=env), [entry("parent-only.txt")])

        ambiguous = base / "non UTF-8 workspace"
        ambiguous.mkdir()
        (ambiguous / "valid.txt").write_text("valid")
        descriptor = os.open(os.fsencode(ambiguous) + b"/bad-\xff.txt", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        os.close(descriptor)
        error("non-UTF-8 path fails closed", run_all(ambiguous, env=env), 2)

        links = base / "symlink confinement"
        links.mkdir()
        (links / "internal").mkdir()
        (links / "internal" / "inside.txt").write_text("inside")
        (links / "outside-link").symlink_to(outside, target_is_directory=True)
        (links / "internal-link").symlink_to(links / "internal", target_is_directory=True)
        link_expected = [entry("internal", "directory"), entry("internal-link", "symlink"),
                         entry("internal/inside.txt"), entry("outside-link", "symlink")]
        success("symlinks are not followed", run_all(links, "--hidden", "--no-ignore", env=env), link_expected)

        limited = base / "limited workspace"
        limited.mkdir()
        for index in range(20):
            (limited / f"f{index:02d}.txt").write_text("x")
        limited_all = [entry(f"f{index:02d}.txt") for index in range(20)]
        success("limit truncates sorted output", run_all(limited, "--limit", "3", env=env), limited_all[:3], True)
        success("exact limit is not truncated", run_all(limited, "--limit", "20", env=env), limited_all, False)
        text_results = run_all(limited, "--limit", "3", env=env, json_output=False)
        expected_text = "f00.txt\nf01.txt\nf02.txt\n... truncated\n".encode()
        record("text output and truncation marker", text_results,
               all(r["code"] == 0 and r["stdout"] == expected_text for r in text_results.values()))

        missing = base / "missing workspace"
        error("missing workspace", run_all(missing, "--yes", env=env), 1)
        not_dir = base / "not a directory"
        not_dir.write_text("x")
        error("workspace is not a directory", run_all(not_dir, "--yes", env=env), 1)
        error("relative workspace", run_all(Path("relative"), "--yes", env=env), 2)
        error("permission is explicit", run_all(root, env=env, permitted=False), 3)
        for name, extra in (("zero limit", ("--limit", "0")), ("excess limit", ("--limit", "513")),
                            ("zero timeout", ("--timeout-ms", "0")), ("excess timeout", ("--timeout-ms", "60001")),
                            ("excess depth", ("--max-depth", "4097")), ("bad type", ("--type", "x")),
                            ("bad backend", ("--backend", "bogus"))):
            error(name, run_all(root, *extra, "--yes", env=env), 2, usage_ok=True)
        error("unknown option", run_all(root, "--unknown", "value", "--yes", env=env), 2, usage_ok=True)

        unreadable = base / "unreadable workspace"
        unreadable.mkdir()
        (unreadable / "open").mkdir()
        (unreadable / "open" / "a.txt").write_text("a")
        (unreadable / "closed").mkdir()
        (unreadable / "closed" / "b.txt").write_text("b")
        (unreadable / "closed").chmod(0)
        try:
            error("unreadable directory fails closed", run_all(unreadable, "--yes", env=env), 2)
        finally:
            (unreadable / "closed").chmod(0o755)

        # Exact public output boundary. All names are ASCII, so Python's canonical JSON
        # length is independent of either implementation's serializer.
        boundary = base / "output boundary"
        prefix = "/".join(["d" * 220] * 8)
        boundary_dir = boundary / prefix
        boundary_dir.mkdir(parents=True)
        names = [f"{index:03d}-" + "x" * 246 for index in range(512)]  # 250 bytes each
        remaining = MAX_OUTPUT - len(encoded({"files": [entry(prefix + "/" + name) for name in names], "truncated": False}))
        assert 0 <= remaining <= 5 * len(names), remaining
        for index in range(len(names)):
            addition = min(5, remaining)
            names[index] += "x" * addition
            remaining -= addition
        assert remaining == 0
        for name in names:
            (boundary_dir / name).write_text("x")
        boundary_expected = [entry(prefix + "/" + name) for name in sorted(names)]
        boundary_payload = {"files": boundary_expected, "truncated": False}
        assert len(encoded(boundary_payload)) == MAX_OUTPUT
        boundary_results = run_all(boundary, "--type", "f", "--limit", "512", env=env, timeout=90)
        record("exact 1 MiB output boundary", boundary_results,
               all(r["code"] == 0 and r["stdout"] == encoded(boundary_payload) for r in boundary_results.values()),
               {p: {"code": r["code"], "bytes": r["stdout_bytes"], "stderr": r["stderr"][:300]}
                for p, r in boundary_results.items() if r["code"] != 0 or r["stdout"] != encoded(boundary_payload)})
        # Add one byte to a name with spare capacity; the same inventory is now one byte over.
        change = next(index for index, name in enumerate(names) if len(name) < 255)
        old = boundary_dir / names[change]
        names[change] += "x"
        old.rename(boundary_dir / names[change])
        over_results = run_all(boundary, "--type", "f", "--limit", "512", env=env, timeout=90)
        error("one byte over 1 MiB output boundary", over_results, 2)

        if args.stress:
            collection = base / "collection boundary"
            collection_prefix = "/".join(["c" * 250] * 14)
            collection_dir = collection / collection_prefix
            collection_dir.mkdir(parents=True)
            for index in range(19000):
                (collection_dir / (f"f{index:05d}-" + "z" * 90)).write_text("x")
            collection_results = run_all(collection, "--type", "f", "--limit", "512", env=env, timeout=180)
            error("64 MiB collection/raw capture limits", collection_results, 2)

            deadline_root = base / "deadline workspace"
            deadline_root.mkdir()
            for index in range(19000):
                (deadline_root / f"deadline-{index:05d}.txt").write_text("x")
            deadline_results = run_all(deadline_root, "--timeout-ms", "1", "--yes", env=env, timeout=30)
            record("one millisecond deadline", deadline_results,
                   all(r["code"] in (0, 4) for r in deadline_results.values()) and
                   any(r["code"] == 4 for r in deadline_results.values()),
                   {p: r["code"] for p, r in deadline_results.items()})

    report = {"harness": str(harness), "native": str(native), "fd": str(fd),
              "paths": list(PATHS), "stress": args.stress, "checks": records,
              "passed": sum(item["ok"] for item in records), "total": len(records),
              "ok": not failures}
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, indent=2, sort_keys=True, ensure_ascii=False) + "\n")
    print(f"{report['passed']}/{report['total']} find conformance checks passed")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
