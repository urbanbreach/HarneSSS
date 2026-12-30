#!/usr/bin/env python3
"""Release pipeline consistency checks.

Checks release.lock against packaging and the release bundle/archive, single-
source caps against gate evidence, parity manifest/markdown agreement, exact
gate-status record coverage, release-acceptance agreement with evidence,
stale release-generation hashes in docs, and `regen_release_metrics.py --check`.

Usage:
  python3 tests/release_consistency.py --project . [--output report.json]
"""
import argparse
import hashlib
import importlib.util
import json
import re
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
DEFAULT_PROJECT = HERE.parent

EXPECTED_CAPS = {
    "harness": 2883584,
    "harness-acp": 3670016,
    "harness-runtime": 6815744,
}
EXPECTED_LOC_LIMIT = 200000
EXPECTED_EXTERNAL = {
    "platform.linux-arm64", "platform.macos-arm64", "platform.windows",
    "platform.termux", "platform.build-ci-matrix",
    "release.artifacts-acceptance", "release.parity-closure",
}


def load_regen(project: Path):
    path = project / "scripts/regen_release_metrics.py"
    if not path.is_file():
        raise SystemExit(f"missing regen script: {path}")
    spec = importlib.util.spec_from_file_location("regen_release_metrics", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def read_lock(path: Path) -> dict:
    values = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if "=" not in line:
            raise AssertionError(f"invalid release.lock line: {line!r}")
        key, value = line.split("=", 1)
        values[key] = value
    return values


def sha256_file(path: Path):
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return None


def resolve_path(project: Path, value: str) -> Path:
    path = Path(value)
    return path if path.is_absolute() else project / path


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--project", type=Path, default=DEFAULT_PROJECT)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    project = args.project.resolve()
    gate_dir = project / "evidence/phase17/release-gate"
    regen = load_regen(project)
    metrics = regen.collect(project, gate_dir)

    checks = []
    failures = []

    def check(name, condition, detail=None):
        if condition:
            checks.append(name)
            print(f"ok: {name}")
        else:
            failures.append({"name": name, "detail": detail})
            print(f"FAIL: {name}: {detail!r}")

    # Single-source caps.
    caps = regen.load_json(project / "bench/caps.json")
    check("bench/caps.json exists and parses", isinstance(caps, dict), caps)
    binary_caps = caps.get("binary_bytes", {}) if isinstance(caps, dict) else {}
    check("single-source binary caps match expected constants",
          binary_caps == EXPECTED_CAPS, binary_caps)
    check("single-source LOC ceiling matches expected constant",
          isinstance(caps, dict) and caps.get("loc_code_lines") == EXPECTED_LOC_LIMIT,
          caps.get("loc_code_lines") if isinstance(caps, dict) else None)
    gates_text = (project / "bench/gates.sh").read_text(encoding="utf-8")
    check("bench/gates.sh reads bench/caps.json", "bench/caps.json" in gates_text)
    check("bench/gates.sh has no hardcoded old binary caps",
          "2883584" not in gates_text and "3670016" not in gates_text and "6815744" not in gates_text)

    # Lock <-> packaging.
    lock = read_lock(project / "release.lock")
    lock_sha = sha256_file(project / "release.lock")
    for key in ("version", "platform", "channel", "archive", "sha256", "url"):
        check(f"release.lock pins {key}", bool(lock.get(key)), lock)
    check("release.lock sha256 is lowercase 64 hex",
          bool(re.fullmatch(r"[0-9a-f]{64}", lock.get("sha256", ""))), lock.get("sha256"))
    formula = (project / "scripts/packaging/homebrew/harness.rb").read_text(encoding="utf-8")
    pkgbuild = (project / "scripts/packaging/aur/PKGBUILD").read_text(encoding="utf-8")
    check("Homebrew formula pins lock version, url, and sha256",
          f'version "{lock.get("version")}"' in formula
          and f'url "{lock.get("url")}"' in formula
          and f'sha256 "{lock.get("sha256")}"' in formula, lock.get("sha256"))
    check("AUR PKGBUILD pins lock version, archive, url, and sha256",
          f"pkgver={lock.get('version')}" in pkgbuild
          and str(lock.get("archive")) in pkgbuild
          and str(lock.get("url")) in pkgbuild
          and f"sha256sums=('{lock.get('sha256')}')" in pkgbuild, lock.get("sha256"))

    # Lock <-> release bundle/archive.
    bundle = regen.load_json(gate_dir / "release-bundle.json")
    check("release-bundle.json exists", isinstance(bundle, dict), bundle)
    if isinstance(bundle, dict):
        check("release bundle matches release.lock archive and sha256",
              bundle.get("archive") == lock.get("archive")
              and bundle.get("sha256") == lock.get("sha256"),
              {"bundle": bundle, "lock": lock})
        archive_path = gate_dir / "release" / str(lock.get("archive"))
        archive_present = archive_path.is_file()
        actual_sha = sha256_file(archive_path) if archive_present else None
        check("local release archive matches lock digest when present",
              (not archive_present) or actual_sha == lock.get("sha256"),
              {"path": str(archive_path), "present": archive_present,
               "actual": actual_sha, "expected": lock.get("sha256")})
        check("release bundle byte size matches local archive when present",
              isinstance(bundle.get("bytes"), int) and bundle.get("bytes") > 0
              and ((not archive_present) or bundle.get("bytes") == archive_path.stat().st_size),
              {"bundle_bytes": bundle.get("bytes"),
               "archive_bytes": archive_path.stat().st_size if archive_present else None})

    # Gate status: exact run coverage, all pass, evidence paths present.
    run_names = re.findall(r"^run\s+([A-Za-z0-9_-]+)", gates_text, re.MULTILINE)
    expected_keys = [name.replace("-", "_") for name in run_names]
    gate = regen.load_json(gate_dir / "logs/gate-status.json")
    check("gate-status.json exists", isinstance(gate, dict), gate)
    if isinstance(gate, dict):
        check("gate-status record count matches gates.sh run count exactly",
              len(gate) == len(expected_keys), {"records": len(gate), "runs": len(expected_keys)})
        check("gate-status keys match gates.sh run names exactly",
              set(gate.keys()) == set(expected_keys),
              {"missing": sorted(set(expected_keys) - set(gate.keys())),
               "extra": sorted(set(gate.keys()) - set(expected_keys))})
        bad = [name for name, entry in gate.items()
               if not isinstance(entry, dict) or entry.get("returncode") != 0]
        check("gate-status records all pass with returncode 0", not bad, bad)
        malformed = []
        missing_paths = []
        for name, entry in gate.items():
            if not isinstance(entry, dict):
                malformed.append(name)
                continue
            if not (isinstance(entry.get("command"), list) and entry["command"]
                    and isinstance(entry.get("log"), str) and entry["log"]
                    and isinstance(entry.get("returncode"), int)):
                malformed.append(name)
            if entry.get("evidence"):
                evidence_path = resolve_path(project, entry["evidence"])
                if not evidence_path.is_file():
                    missing_paths.append(entry["evidence"])
        check("gate-status entries include command, log, returncode, and existing evidence",
              not malformed and not missing_paths,
              {"malformed": malformed, "missing": missing_paths})

    # LOC ceiling and binary caps from gate evidence.
    loc = metrics["loc"]
    check("loc.json exists", isinstance(loc, dict), loc)
    if isinstance(loc, dict):
        total = loc.get("total", {})
        check("loc.json ceiling matches single-source LOC cap",
              loc.get("code_ceiling") == EXPECTED_LOC_LIMIT, loc.get("code_ceiling"))
        check("LOC within single-source ceiling and marked within",
              isinstance(total.get("code"), int) and total["code"] <= EXPECTED_LOC_LIMIT
              and loc.get("within_code_ceiling") is True,
              {"code": total.get("code"), "ceiling": EXPECTED_LOC_LIMIT,
               "within": loc.get("within_code_ceiling")})
    for name in ("harness", "harness-runtime", "harness-acp"):
        data = metrics["binaries"].get(name)
        cap = EXPECTED_CAPS[name]
        size = data.get("size_bytes") if isinstance(data, dict) else None
        check(f"{name} binary recorded and within cap",
              isinstance(size, int) and 0 < size <= cap, {"size": size, "cap": cap})
    check("harness-manager and harness-native binary records exist",
          all(isinstance(metrics["binaries"].get(name), dict)
              for name in ("harness-manager", "harness-native")))

    # Parity manifest/status vs docs/parity.md.
    parity = regen.load_json(project / "docs/parity.json")
    parity_md = (project / "docs/parity.md").read_text(encoding="utf-8")
    rows = parity.get("rows", []) if isinstance(parity, dict) else []
    check("parity manifest has 139 rows", len(rows) == 139, len(rows))
    statuses = {}
    for row in rows:
        statuses[row.get("status")] = statuses.get(row.get("status"), 0) + 1
    expected_summary = (
        f"{len(rows)} rows: {statuses.get('complete', 0)} `complete`, "
        f"{statuses.get('in_progress', 0)} `in_progress`, "
        f"{statuses.get('pending', 0)} `pending`, and "
        f"{statuses.get('external', 0)} `external`"
    )
    check("parity.md summary matches docs/parity.json row/status counts",
          expected_summary in parity_md, expected_summary)
    manifest_ids = {row.get("id") for row in rows}
    md_status = {}
    for line in parity_md.splitlines():
        if line.startswith("| `"):
            cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
            if len(cells) >= 2:
                rid = cells[0].strip("`")
                if rid in manifest_ids:
                    md_status[rid] = cells[-1]
    mismatched = []
    for row in rows:
        rid = row.get("id")
        if md_status.get(rid) != row.get("status"):
            mismatched.append({"id": rid, "json": row.get("status"), "md": md_status.get(rid)})
    check("parity.md table rows mirror every manifest row status",
          not mismatched and len(md_status) == len(rows),
          {"mismatched": mismatched[:10], "md_rows": len(md_status), "json_rows": len(rows)})
    external_ids = {row.get("id") for row in rows if row.get("status") == "external"}
    check("parity statuses are complete or explicitly external",
          statuses == {"complete": len(rows) - len(EXPECTED_EXTERNAL),
                       "external": len(EXPECTED_EXTERNAL)}
          and external_ids == EXPECTED_EXTERNAL, statuses)

    # Acceptance fields match evidence.
    acceptance = regen.load_json(project / "evidence/phase17/release-acceptance.json")
    check("release-acceptance.json exists", isinstance(acceptance, dict), acceptance)
    if isinstance(acceptance, dict):
        rg = acceptance.get("release_gate", {})
        check("acceptance gate records match gate-status exactly",
              isinstance(gate, dict)
              and rg.get("records_total") == len(gate)
              and rg.get("records_passed") == sum(1 for entry in gate.values() if entry.get("returncode") == 0)
              and rg.get("returncode") == 0,
              {"records_total": rg.get("records_total"), "records_passed": rg.get("records_passed"),
               "returncode": rg.get("returncode"), "gate_records": len(gate) if isinstance(gate, dict) else None})
        if metrics["debug_tests"]:
            check("acceptance debug test counts match test-debug.log",
                  rg.get("debug_tests") == {
                      "passed": metrics["debug_tests"]["passed"],
                      "executed": metrics["debug_tests"]["executed"],
                      "cached": metrics["debug_tests"]["cached"],
                      "failed": metrics["debug_tests"]["failed"],
                  }, {"acceptance": rg.get("debug_tests"), "log": metrics["debug_tests"]})
        if metrics["release_tests"]:
            check("acceptance release test counts match test-release.log",
                  rg.get("release_tests") == {
                      "passed": metrics["release_tests"]["passed"],
                      "executed": metrics["release_tests"]["executed"],
                      "failed": metrics["release_tests"]["failed"],
                  }, {"acceptance": rg.get("release_tests"), "log": metrics["release_tests"]})
        lint_acc = rg.get("lint", {})
        lint_entry = gate.get("lint", {}) if isinstance(gate, dict) else {}
        check("acceptance lint fields match gate log and blood-lint.json",
              lint_acc.get("returncode") == lint_entry.get("returncode")
              and lint_acc.get("advice_visible") == metrics["lint_advice"]
              and lint_acc.get("allowlisted_rule_classes") == metrics["allow_classes"]
              and lint_acc.get("config") == "blood-lint.json",
              {"acceptance": lint_acc, "gate": lint_entry, "advice": metrics["lint_advice"],
               "allow": metrics["allow_classes"]})
        if isinstance(loc, dict):
            loc_acc = rg.get("loc", {})
            expected_lang = {}
            for key, label in (("blood", "Blood"), ("python", "Python"), ("shell", "Shell"), ("c", "C")):
                entry = (loc.get("languages", {}) or {}).get(label)
                if isinstance(entry, dict):
                    expected_lang[key] = entry.get("code")
            check("acceptance LOC fields match loc.json and caps",
                  loc_acc.get("code_lines") == loc.get("total", {}).get("code")
                  and loc_acc.get("files") == loc.get("total", {}).get("files")
                  and loc_acc.get("production_code") == loc.get("production", {}).get("code")
                  and loc_acc.get("test_code") == loc.get("tests", {}).get("code")
                  and loc_acc.get("ceiling") == EXPECTED_LOC_LIMIT
                  and loc_acc.get("language_breakdown") == expected_lang,
                  {"acceptance": loc_acc, "loc_total": loc.get("total"),
                   "expected_lang": expected_lang})
        core_acc = rg.get("core_reachability", {})
        core_evidence = metrics["core_reachability"] if isinstance(metrics["core_reachability"], dict) else {}
        core_ok = core_acc.get("ok") == core_evidence.get("ok")
        binary_ok = True
        binary_detail = {}
        for acc_key, bin_key in (
            ("launcher", "harness"), ("acp", "harness-acp"), ("runtime", "harness-runtime"),
            ("manager", "harness-manager"), ("native", "harness-native"),
        ):
            binary = metrics["binaries"].get(bin_key)
            if not isinstance(binary, dict):
                binary_ok = False
                binary_detail[bin_key] = "missing"
                continue
            if (core_acc.get(f"{acc_key}_bytes") != binary.get("size_bytes")
                    or core_acc.get(f"{acc_key}_sha256") != binary.get("sha256")):
                binary_ok = False
                binary_detail[bin_key] = {"acceptance": (core_acc.get(f"{acc_key}_bytes"),
                                                         core_acc.get(f"{acc_key}_sha256")),
                                          "evidence": (binary.get("size_bytes"), binary.get("sha256"))}
        check("acceptance core reachability and binary hashes match evidence",
              core_ok and binary_ok, {"core_ok": core_ok, "binary": binary_detail})
        startup = metrics["startup"]
        if isinstance(startup, dict) and isinstance(startup.get("records"), list):
            expected_startup = {record["metric"]: bool(record.get("passed"))
                                for record in startup["records"] if isinstance(record, dict) and record.get("metric")}
            check("acceptance startup gates match startup/gates.json",
                  rg.get("startup_gates") == expected_startup,
                  {"acceptance": rg.get("startup_gates"), "evidence": expected_startup})
        contract = metrics["contract"]
        if isinstance(contract, dict):
            check("acceptance contract freeze matches contract-freeze.json",
                  rg.get("contract_freeze_v2") == {
                      "ok": contract.get("ok"),
                      "manifest_files": contract.get("manifest_files"),
                      "parity_rows": contract.get("parity_rows"),
                  }, {"acceptance": rg.get("contract_freeze_v2"), "evidence": contract})
        clean = metrics["clean_room"]
        if isinstance(clean, dict):
            expected_clean = {
                "ok": clean.get("ok"),
                "checks": len(clean.get("checks", [])) if isinstance(clean.get("checks"), list) else None,
                "acp_checks": clean.get("acp_checks"),
            }
            check("acceptance clean-room fields match clean-room.json",
                  rg.get("clean_room") == expected_clean,
                  {"acceptance": rg.get("clean_room"), "evidence": expected_clean})
        search = metrics["search_ab"]
        if isinstance(search, dict):
            violations = search.get("violations")
            expected_violations = len(violations) if isinstance(violations, list) else violations
            search_acc = rg.get("search_ab", {})
            check("acceptance search A/B fields match search-ab.json",
                  search_acc.get("gate_passed") == search.get("gate_passed")
                  and search_acc.get("status") == search.get("status")
                  and search_acc.get("budget") == search.get("budget")
                  and search_acc.get("violations") == expected_violations,
                  {"acceptance": search_acc, "evidence": search})
        rl = acceptance.get("release_lock", {})
        check("acceptance release lock matches release.lock and release bundle",
              rl.get("archive") == lock.get("archive")
              and rl.get("bytes") == (bundle or {}).get("bytes")
              and rl.get("sha256") == lock.get("sha256")
              and rl.get("lock_sha256") == lock_sha
              and rl.get("reproducibility_checks") == metrics["repro_checks"]
              and rl.get("bootstrap_checks") == metrics["boot_checks"],
              {"acceptance": rl, "lock_sha": lock_sha, "bundle": bundle,
               "repro": metrics["repro_checks"], "boot": metrics["boot_checks"]})
        ci = acceptance.get("ci_status", {})
        hosted = ci.get("hosted_ci_run")
        check("acceptance ci_status records hosted CI state correctly",
              isinstance(hosted, bool)
              and (hosted or bool(ci.get("reason")))
              and (metrics["pm_checks"] is None or ci.get("platform_matrix_checks") == metrics["pm_checks"]),
              {"hosted_ci_run": hosted, "reason": ci.get("reason"),
               "platform_matrix_checks": ci.get("platform_matrix_checks"),
               "evidence_checks": metrics["pm_checks"]})
        pub = acceptance.get("publication", {})
        check("acceptance publication flag is boolean",
              isinstance(pub.get("published_to_github_releases"), bool), pub)

    # No stale release-generation hashes in docs.
    doc_paths = [project / rel for rel in regen.MARKDOWN_TARGETS if (project / rel).is_file()]
    # docs/decisions.md is a historical decision log; active release docs are
    # the regenerated metric targets plus other current docs.
    doc_paths += [path for path in sorted((project / "docs").glob("*.md"))
                  if path.name != "decisions.md"]
    seen_paths = set()
    stale = []
    current_prefixes = set()
    for value in (metrics["archive_sha256"], lock_sha):
        if value:
            current_prefixes.add(value[:8])
    legacy_prefixes = set(regen.LEGACY_ARCHIVE_PREFIXES) | set(regen.LEGACY_LOCK_PREFIXES)
    for path in doc_paths:
        resolved = path.resolve()
        if resolved in seen_paths:
            continue
        seen_paths.add(resolved)
        text = path.read_text(encoding="utf-8")
        for token in re.findall(r"(?<![0-9a-f])[0-9a-f]{8,64}(?![0-9a-f])", text):
            for prefix in legacy_prefixes:
                if token.startswith(prefix) and prefix not in current_prefixes:
                    stale.append({"file": regen.relpath(path, project), "hash": token[:16], "prefix": prefix})
    check("docs contain no stale release-generation hashes", not stale, stale)

    # regen --check.
    regen_result = subprocess.run(
        [sys.executable, str(project / "scripts/regen_release_metrics.py"),
         "--project", str(project), "--check"],
        cwd=str(project), capture_output=True, text=True,
    )
    check("regen_release_metrics.py --check passes", regen_result.returncode == 0,
          (regen_result.stdout + regen_result.stderr)[-1000:])

    report = {
        "ok": not failures,
        "checks": checks,
        "failures": failures,
        "gate_records": len(gate) if isinstance(gate, dict) else None,
        "parity_rows": len(rows),
    }
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(f"summary: {len(checks)} checks, {len(failures)} failures")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
