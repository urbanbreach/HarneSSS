#!/usr/bin/env python3
"""Count project source LOC, adding Blood support missing from tokei 15."""
import argparse
import json
import os
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parent.parent
SUFFIXES = {".blood", ".py", ".c", ".sh"}
EXCLUDED = {"evidence", "target", "node_modules", "vendor"}


def sources():
    files = []
    for path in ROOT.rglob("*"):
        if not path.is_file() or path.suffix not in SUFFIXES:
            continue
        relative = path.relative_to(ROOT)
        if any(part.startswith(".") or part in EXCLUDED for part in relative.parts):
            continue
        files.append(relative)
    return sorted(files)


def count_blood(path):
    blanks = code = comments = 0
    in_block_string = False
    for line in path.read_text().splitlines():
        stripped = line.strip()
        if in_block_string:
            code += 1
            if '"""' in line:
                in_block_string = False
            continue
        if not stripped:
            blanks += 1
        elif stripped.startswith("//"):
            comments += 1
        else:
            code += 1
        if '"""' in line and line.count('"""') % 2 == 1:
            in_block_string = True
    return {
        "name": str(path.relative_to(ROOT)),
        "lines": blanks + code + comments,
        "code": code,
        "comments": comments,
        "blanks": blanks,
    }


def count_other(path, suffix):
    blanks = code = comments = 0
    in_c_block = False
    for line in path.read_text(errors="replace").splitlines():
        stripped = line.strip()
        if suffix == ".c" and in_c_block:
            comments += 1
            if "*/" in stripped:
                in_c_block = False
            continue
        if not stripped:
            blanks += 1
        elif stripped.startswith("#") or stripped.startswith("//"):
            comments += 1
        else:
            code += 1
        if suffix == ".c" and "/*" in stripped and "*/" not in stripped:
            in_c_block = True
    return {
        "name": str(path.relative_to(ROOT)),
        "lines": blanks + code + comments,
        "code": code,
        "comments": comments,
        "blanks": blanks,
    }


def fallback_language(files, suffix):
    reports = [count_other(ROOT / path, suffix) for path in files]
    return {
        "files": len(reports),
        "lines": sum(report["lines"] for report in reports),
        "code": sum(report["code"] for report in reports),
        "comments": sum(report["comments"] for report in reports),
        "blanks": sum(report["blanks"] for report in reports),
        "reports": reports,
        "inaccurate": False,
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", required=True)
    parser.add_argument("--tokei", default=os.environ.get("TOKEI", "tokei"))
    parser.add_argument("--max-code", type=int, default=None,
                        help="fail after writing the report if total code lines exceed this ceiling")
    args = parser.parse_args()
    files = sources()
    blood_files = [path for path in files if path.suffix == ".blood"]
    other_files = [str(path) for path in files if path.suffix != ".blood"]
    reports = [count_blood(ROOT / path) for path in blood_files]
    blood = {
        "files": len(reports),
        "lines": sum(report["lines"] for report in reports),
        "code": sum(report["code"] for report in reports),
        "comments": sum(report["comments"] for report in reports),
        "blanks": sum(report["blanks"] for report in reports),
        "reports": reports,
    }
    try:
        completed = subprocess.run(
            [args.tokei, "--output", "json", *other_files],
            cwd=ROOT,
            check=True,
            capture_output=True,
            text=True,
        )
        tokei = json.loads(completed.stdout)
        tokei.pop("Total", None)
        version = subprocess.check_output([args.tokei, "--version"], text=True).strip()
        for language in tokei.values():
            language["files"] = len(language.get("reports", []))
            language["lines"] = language["blanks"] + language["code"] + language["comments"]
        methodology = "tokei for C/Python/Shell; bench/loc.py for Blood because tokei 15 has no Blood language definition. Blank, // comment, and code lines are counted; triple-quoted block-string lines remain code."
    except (FileNotFoundError, subprocess.CalledProcessError, json.JSONDecodeError):
        tokei = {
            "C": fallback_language([path for path in files if path.suffix == ".c"], ".c"),
            "Python": fallback_language([path for path in files if path.suffix == ".py"], ".py"),
            "Shell": fallback_language([path for path in files if path.suffix == ".sh"], ".sh"),
        }
        version = "python fallback (tokei unavailable)"
        methodology = "python fallback for C/Python/Shell when tokei is unavailable; bench/loc.py for Blood. Blank, comment, and code lines are counted."
    languages = {**tokei, "Blood": blood}
    total = {
        key: sum(language[key] for language in languages.values())
        for key in ("lines", "code", "comments", "blanks")
    }
    total["files"] = sum(language.get("files", len(language.get("reports", []))) for language in languages.values())
    components = {}
    production = {"files": 0, "lines": 0, "code": 0, "comments": 0, "blanks": 0}
    tests = {"files": 0, "lines": 0, "code": 0, "comments": 0, "blanks": 0}
    for language_name, language in languages.items():
        for report in language.get("reports", []):
            name = report.get("name", "")
            stats = report.get("stats", report)
            if "lines" not in stats:
                stats = dict(stats)
                stats["lines"] = stats.get("blanks", 0) + stats.get("code", 0) + stats.get("comments", 0)
            top = name.split("/", 1)[0] if "/" in name else "(root)"
            bucket = components.setdefault(top, {"files": 0, "lines": 0, "code": 0, "comments": 0, "blanks": 0})
            is_test = (name.startswith("tests/") and top == "tests") or name.endswith("_tests.blood") or name.endswith("_tests.py")
            target = tests if is_test else production
            for key in ("files", "lines", "code", "comments", "blanks"):
                value = 1 if key == "files" else stats.get(key, 0)
                bucket[key] += value
                target[key] += value
    result = {
        "methodology": methodology,
        "tokei_version": version,
        "languages": languages,
        "components": dict(sorted(components.items(), key=lambda item: (-item[1]["code"], item[0]))),
        "production": production,
        "tests": tests,
        "total": total,
    }
    if args.max_code is not None:
        if args.max_code < 0:
            parser.error("--max-code must be non-negative")
        result["code_ceiling"] = args.max_code
        result["within_code_ceiling"] = total["code"] <= args.max_code
    output = Path(args.output)
    if not output.is_absolute():
        output = ROOT / output
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps({"total": total, "languages": {name: {key: value[key] for key in ("files", "lines", "code")} for name, value in languages.items()}}, indent=2))
    if args.max_code is not None and total["code"] > args.max_code:
        raise SystemExit(f"code-line ceiling exceeded: {total['code']} > {args.max_code}; report: {output}")


if __name__ == "__main__":
    main()
