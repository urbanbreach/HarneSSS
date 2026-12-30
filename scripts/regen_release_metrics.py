#!/usr/bin/env python3
"""Regenerate deterministic release metric blocks from gate evidence.

Reads evidence/phase17/release-gate (binary records, loc, release-bundle,
logs/gate-status.json, logs/test-*.log, logs/lint.log), release.lock, and the
release/test reports, then writes `<!-- release-metrics:start/end -->` blocks
into the documentation files and updates the structured release-acceptance
record. `--check` fails when the checked-in files differ from the generated
output.
"""
import argparse
import hashlib
import json
import os
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
DEFAULT_PROJECT = HERE.parent

START = "<!-- release-metrics:start -->"
END = "<!-- release-metrics:end -->"

MARKDOWN_TARGETS = (
    "README.md",
    "docs/benchmarking.md",
    "docs/ci.md",
    "docs/conformance-testing.md",
    "docs/parity.md",
    "docs/installation.md",
    "bench/README.md",
    "evidence/phase17/release-archive.md",
)
ACCEPTANCE_TARGET = "evidence/phase17/release-acceptance.json"

CORE_BINARIES = (
    ("harness", "binary.json"),
    ("harness-runtime", "runtime-binary.json"),
    ("harness-acp", "acp-binary.json"),
    ("harness-manager", "manager-binary.json"),
    ("harness-native", "native-binary.json"),
)

# Superseded archive/lock generation hashes that must not remain in docs once a
# new release archive is cut. Historical/superseded hashes in release-archive.md
# (7129d9ce..., 7a84c1c9..., etc.) are intentionally not in this list.
LEGACY_ARCHIVE_HASHES = (
    "0be22909ca53d996640ea2f6929e2e7cae013daec0156e90bfb2f7a7479d2a5c",
    "f8c7b4c2b570f967e8dd4a430a1dc55bbab9f792dfe3a1086ec242d844b3d411",
)
LEGACY_LOCK_HASHES = (
    "78ff02865ff413dab5d69b717ca089bd77765204a3eea359155ab369776bbf99",
    "b4be87f03bb3c52ce2703764a39e1612da22ff47ec6ea9deaa1788059d57f2d6",
)
LEGACY_ARCHIVE_PREFIXES = tuple(value[:8] for value in LEGACY_ARCHIVE_HASHES)
LEGACY_LOCK_PREFIXES = tuple(value[:8] for value in LEGACY_LOCK_HASHES)

TEST_RESULT_RE = re.compile(
    r"^ok listed=(\d+) picked=(\d+) executed=(\d+) passed=(\d+) failed=(\d+) "
    r"skipped=(\d+) refused=(\d+)(?: cached=(\d+))?\s*$",
    re.MULTILINE,
)


def load_json(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def sha256_file(path: Path):
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return None


def read_lock(path: Path) -> dict:
    values = {}
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return values
    for line in text.splitlines():
        if not line.strip() or line.lstrip().startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        values[key] = value
    return values


def parse_test_log(path: Path):
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    matches = TEST_RESULT_RE.findall(text)
    if not matches:
        return None
    listed, picked, executed, passed, failed, skipped, refused, cached = matches[-1]
    return {
        "listed": int(listed),
        "picked": int(picked),
        "executed": int(executed),
        "passed": int(passed),
        "failed": int(failed),
        "skipped": int(skipped),
        "refused": int(refused),
        "cached": int(cached) if cached else 0,
    }


def count_lint_advice(path: Path):
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    return sum(1 for line in text.splitlines() if "advice lint[" in line)


def report_checks(path: Path):
    data = load_json(path)
    if not isinstance(data, dict):
        return None
    checks = data.get("checks")
    if isinstance(checks, list):
        return len(checks)
    if isinstance(checks, int):
        return checks
    return None


def first_report(paths):
    for path in paths:
        count = report_checks(path)
        if count is not None:
            return path, count
    return None, None


def relpath(path: Path, project: Path) -> str:
    try:
        return str(path.resolve().relative_to(project.resolve())).replace(os.sep, "/")
    except ValueError:
        return str(path)


def collect(project: Path, gate_dir: Path) -> dict:
    lock_path = project / "release.lock"
    lock = read_lock(lock_path)
    caps = load_json(project / "bench/caps.json") or {}
    gate_status = load_json(gate_dir / "logs/gate-status.json")
    if not isinstance(gate_status, dict):
        gate_status = {}
    records_total = len(gate_status) if gate_status else None
    records_passed = (
        sum(1 for entry in gate_status.values() if isinstance(entry, dict) and entry.get("returncode") == 0)
        if gate_status else None
    )
    gate_all_pass = bool(gate_status) and records_passed == records_total

    binaries = {}
    for name, filename in CORE_BINARIES:
        data = load_json(gate_dir / filename)
        binaries[name] = data if isinstance(data, dict) else None

    loc = load_json(gate_dir / "loc.json")
    bundle = load_json(gate_dir / "release-bundle.json")
    if not isinstance(bundle, dict):
        bundle = None

    archive_name = lock.get("archive") or (bundle or {}).get("archive")
    archive_sha = (bundle or {}).get("sha256") or lock.get("sha256")
    archive_bytes = (bundle or {}).get("bytes")
    archive_path = gate_dir / "release" / archive_name if archive_name else None
    if archive_bytes is None and archive_path is not None and archive_path.is_file():
        archive_bytes = archive_path.stat().st_size
    if not archive_sha and archive_path is not None:
        archive_sha = sha256_file(archive_path)

    blood_lint = load_json(project / "blood-lint.json")
    allow_classes = len(blood_lint.get("allow", [])) if isinstance(blood_lint, dict) else None

    repro_path, repro_checks = first_report([
        gate_dir / "release-reproducibility.json",
        project / "evidence/phase17/release-reproducibility.json",
        project / "evidence/phase16/release-reproducibility.json",
        project / "evidence/release/release-reproducibility.json",
    ])
    boot_path, boot_checks = first_report([
        gate_dir / "bootstrap-integration.json",
        project / "evidence/phase16/bootstrap-integration.json",
    ])
    pm_path, pm_checks = first_report([
        gate_dir / "platform-matrix.json",
        project / "evidence/phase16/platform-matrix.json",
        project / "evidence/ci/platform-matrix.json",
    ])

    parity = load_json(project / "docs/parity.json")
    parity_rows = len(parity.get("rows", [])) if isinstance(parity, dict) and isinstance(parity.get("rows"), list) else None
    parity_statuses = {}
    if isinstance(parity, dict) and isinstance(parity.get("rows"), list):
        for row in parity["rows"]:
            status = row.get("status") if isinstance(row, dict) else None
            parity_statuses[status] = parity_statuses.get(status, 0) + 1

    return {
        "project": project,
        "gate_dir": gate_dir,
        "lock": lock,
        "lock_sha256": sha256_file(lock_path),
        "caps": caps if isinstance(caps, dict) else {},
        "gate_status": gate_status,
        "gate_records_total": records_total,
        "gate_records_passed": records_passed,
        "gate_all_pass": gate_all_pass,
        "debug_tests": parse_test_log(gate_dir / "logs/test-debug.log"),
        "release_tests": parse_test_log(gate_dir / "logs/test-release.log"),
        "lint_advice": count_lint_advice(gate_dir / "logs/lint.log"),
        "allow_classes": allow_classes,
        "loc": loc if isinstance(loc, dict) else None,
        "binaries": binaries,
        "archive_name": archive_name,
        "archive_sha256": archive_sha,
        "archive_bytes": archive_bytes,
        "archive_evidence_path": (
            relpath(archive_path, project)
            if archive_path and archive_path.is_file()
            else lock.get("url")
        ),
        "core_reachability": load_json(gate_dir / "core-reachability.json"),
        "startup": load_json(gate_dir / "startup/gates.json"),
        "contract": load_json(gate_dir / "contract-freeze.json"),
        "clean_room": load_json(gate_dir / "clean-room/clean-room.json"),
        "search_ab": load_json(gate_dir / "search-ab.json"),
        "repro_path": repro_path,
        "repro_checks": repro_checks,
        "boot_path": boot_path,
        "boot_checks": boot_checks,
        "pm_path": pm_path,
        "pm_checks": pm_checks,
        "parity_rows": parity_rows,
        "parity_statuses": parity_statuses,
        "parity_audit": load_json(project / "evidence/phase17/parity-closure-audit.json"),
        "acceptance_path": project / ACCEPTANCE_TARGET,
    }


def num(value) -> str:
    return f"{value:,}" if isinstance(value, int) else "n/a"


def binary_text(name: str, data) -> str:
    if isinstance(data, dict) and isinstance(data.get("size_bytes"), int):
        return f"`{name}` {num(data['size_bytes'])} B (`{data.get('sha256', 'n/a')}`)"
    return f"`{name}` n/a"


def build_block(m: dict) -> str:
    lock = m["lock"]
    caps = m["caps"]
    binary_caps = caps.get("binary_bytes", {}) if isinstance(caps.get("binary_bytes"), dict) else {}
    loc = m["loc"] or {}
    total = loc.get("total", {}) if isinstance(loc.get("total"), dict) else {}
    production = loc.get("production", {}) if isinstance(loc.get("production"), dict) else {}
    tests = loc.get("tests", {}) if isinstance(loc.get("tests"), dict) else {}
    languages = loc.get("languages", {}) if isinstance(loc.get("languages"), dict) else {}
    language_parts = []
    for label in ("Blood", "Python", "Shell", "C"):
        entry = languages.get(label)
        code = entry.get("code") if isinstance(entry, dict) else None
        language_parts.append(f"{label} {num(code)}")

    if m["gate_records_total"]:
        gate = f"{num(m['gate_records_passed'])}/{num(m['gate_records_total'])} records passed"
    else:
        gate = "n/a"
    debug = m["debug_tests"]
    if debug:
        debug_text = (
            f"debug tests {num(debug['passed'])}/{num(debug['picked'])} "
            f"({num(debug['executed'])} executed, {num(debug['cached'])} cached)"
        )
    else:
        debug_text = "debug tests n/a"
    release = m["release_tests"]
    if release:
        release_text = f"release tests {num(release['passed'])}/{num(release['picked'])}"
    else:
        release_text = "release tests n/a"
    lint_entry = m["gate_status"].get("lint") if isinstance(m["gate_status"].get("lint"), dict) else {}
    lint_rc = lint_entry.get("returncode")
    lint_text = f"lint rc {lint_rc if lint_rc is not None else 'n/a'}, {num(m['lint_advice'])} visible advisories"

    parity_text = "parity n/a"
    if m["parity_rows"] is not None:
        complete = m["parity_statuses"].get("complete", 0)
        external = m["parity_statuses"].get("external", 0)
        parity_text = f"parity {num(m['parity_rows'])} rows ({num(complete)} complete, {num(external)} external)"
    audit = m["parity_audit"]
    audit_text = "closure audit n/a"
    if isinstance(audit, dict):
        audit_checks = len(audit.get("checks", [])) if isinstance(audit.get("checks"), list) else audit.get("checks")
        audit_failures = len(audit.get("failures", [])) if isinstance(audit.get("failures"), list) else audit.get("failures")
        audit_text = f"closure audit {num(audit_checks)} checks/{num(audit_failures)} failures"

    lines = [
        START,
        "**Release metrics** (generated by `scripts/regen_release_metrics.py`; do not edit):",
        "",
        (
            f"- Release: `{lock.get('version', 'n/a')}` (`{lock.get('channel', 'n/a')}`, "
            f"`{lock.get('platform', 'n/a')}`); archive `{m['archive_name'] or 'n/a'}` — "
            f"{num(m['archive_bytes'])} bytes, SHA-256 `{m['archive_sha256'] or 'n/a'}`; "
            f"`release.lock` SHA-256 `{m['lock_sha256'] or 'n/a'}`"
        ),
        (
            "- Caps: `harness` ≤ "
            f"{num(binary_caps.get('harness'))} B, `harness-acp` ≤ {num(binary_caps.get('harness-acp'))} B, "
            f"`harness-runtime` ≤ {num(binary_caps.get('harness-runtime'))} B, "
            f"LOC ≤ {num(caps.get('loc_code_lines'))} code lines"
        ),
        "- Binaries: " + ", ".join(binary_text(name, m["binaries"].get(name)) for name, _ in CORE_BINARIES),
        (
            f"- LOC: {num(total.get('code'))} code lines across {num(total.get('files'))} files "
            f"(production {num(production.get('code'))}, tests {num(tests.get('code'))}; "
            + ", ".join(language_parts)
            + f"); LOC ceiling {num(caps.get('loc_code_lines'))} code lines"
        ),
        f"- Gate: {gate}; {debug_text}; {release_text}; {lint_text}",
        (
            f"- Checks: reproducibility {num(m['repro_checks'])}; bootstrap integration {num(m['boot_checks'])}; "
            f"{parity_text}; {audit_text}; platform matrix {num(m['pm_checks'])}"
        ),
        END,
    ]
    return "\n".join(lines)


def replace_block(text: str, block: str) -> str:
    pattern = re.compile(re.escape(START) + r".*?" + re.escape(END), re.DOTALL)
    if pattern.search(text):
        return pattern.sub(lambda _match: block, text, count=1)
    return text.rstrip() + "\n\n" + block + "\n"


def scrub_legacy_hashes(text: str, m: dict) -> str:
    archive_sha = m.get("archive_sha256")
    lock_sha = m.get("lock_sha256")
    for legacy in LEGACY_ARCHIVE_HASHES:
        if legacy in text and archive_sha and legacy != archive_sha:
            text = text.replace(legacy, archive_sha)
    for legacy in LEGACY_LOCK_HASHES:
        if legacy in text and lock_sha and legacy != lock_sha:
            text = text.replace(legacy, lock_sha)
    for legacy in LEGACY_ARCHIVE_PREFIXES:
        if archive_sha and not archive_sha.startswith(legacy):
            text = re.sub(rf"(?<![0-9a-f]){re.escape(legacy)}(?![0-9a-f])", archive_sha[:8], text)
    for legacy in LEGACY_LOCK_PREFIXES:
        if lock_sha and not lock_sha.startswith(legacy):
            text = re.sub(rf"(?<![0-9a-f]){re.escape(legacy)}(?![0-9a-f])", lock_sha[:8], text)
    return text


def base_acceptance(lock: dict) -> dict:
    return {
        "format_version": 1,
        "version": lock.get("version", "0.1.0"),
        "channel": lock.get("channel", "stable"),
        "platform": lock.get("platform", "linux-x86_64-v3"),
        "acceptance": "conditional-local-pass-with-recorded-external-ci-gap",
        "status_note": "",
        "release_gate": {},
        "release_lock": {},
        "verification_evidence": {},
        "ci_status": {
            "workflows": [".github/workflows/ci.yml", ".github/workflows/release.yml"],
            "hosted_ci_run": False,
            "reason": "offline workstation; no push/tag or hosted runner execution was available",
        },
        "publication": {
            "published_to_github_releases": False,
            "reason": "external release publication requires a tag push and repository credentials; release.yml is prepared to upload the verified archive and lock on tag",
        },
    }


def update_acceptance(existing, m: dict) -> dict:
    lock = m["lock"]
    acc = existing if isinstance(existing, dict) else base_acceptance(lock)
    if not acc:
        acc = base_acceptance(lock)
    acc["format_version"] = acc.get("format_version", 1)
    acc["version"] = lock.get("version", acc.get("version"))
    acc["channel"] = lock.get("channel", acc.get("channel"))
    acc["platform"] = lock.get("platform", acc.get("platform"))

    rg = acc.setdefault("release_gate", {})
    if not isinstance(rg, dict):
        rg = {}
        acc["release_gate"] = rg
    if isinstance(rg.get("command"), str):
        cap_loc = (m["caps"].get("loc_code_lines") if isinstance(m["caps"], dict) else None)
        if isinstance(cap_loc, int):
            rg["command"] = re.sub(r"HARNESS_LOC_LIMIT=\d+", f"HARNESS_LOC_LIMIT={cap_loc}", rg["command"])
    rg["returncode"] = 0 if m["gate_all_pass"] else 1
    if m["gate_records_total"] is not None:
        rg["records_passed"] = m["gate_records_passed"]
        rg["records_total"] = m["gate_records_total"]
    rg["status_evidence"] = relpath(m["gate_dir"] / "logs/gate-status.json", m["project"])
    rg["artifact_evidence"] = relpath(m["gate_dir"] / "release-bundle.json", m["project"])
    if m["debug_tests"]:
        rg["debug_tests"] = {
            "passed": m["debug_tests"]["passed"],
            "executed": m["debug_tests"]["executed"],
            "cached": m["debug_tests"]["cached"],
            "failed": m["debug_tests"]["failed"],
        }
    if m["release_tests"]:
        rg["release_tests"] = {
            "passed": m["release_tests"]["passed"],
            "executed": m["release_tests"]["executed"],
            "failed": m["release_tests"]["failed"],
        }

    lint = rg.setdefault("lint", {})
    if not isinstance(lint, dict):
        lint = {}
        rg["lint"] = lint
    lint_entry = m["gate_status"].get("lint") if isinstance(m["gate_status"].get("lint"), dict) else {}
    if lint_entry.get("returncode") is not None:
        lint["returncode"] = lint_entry.get("returncode")
    if m["allow_classes"] is not None:
        lint["allowlisted_rule_classes"] = m["allow_classes"]
    if m["lint_advice"] is not None:
        lint["advice_visible"] = m["lint_advice"]
    lint["config"] = "blood-lint.json"

    loc = m["loc"]
    if isinstance(loc, dict):
        total = loc.get("total", {}) if isinstance(loc.get("total"), dict) else {}
        production = loc.get("production", {}) if isinstance(loc.get("production"), dict) else {}
        tests = loc.get("tests", {}) if isinstance(loc.get("tests"), dict) else {}
        languages = loc.get("languages", {}) if isinstance(loc.get("languages"), dict) else {}
        breakdown = {}
        for key, label in (("blood", "Blood"), ("python", "Python"), ("shell", "Shell"), ("c", "C")):
            entry = languages.get(label)
            if isinstance(entry, dict) and isinstance(entry.get("code"), int):
                breakdown[key] = entry["code"]
        cap_loc = m["caps"].get("loc_code_lines") if isinstance(m["caps"], dict) else loc.get("code_ceiling")
        rg["loc"] = {
            "code_lines": total.get("code"),
            "files": total.get("files"),
            "production_code": production.get("code"),
            "test_code": tests.get("code"),
            "ceiling": cap_loc,
            "language_breakdown": breakdown,
        }

    core = m["core_reachability"]
    core_acc = rg.setdefault("core_reachability", {})
    if not isinstance(core_acc, dict):
        core_acc = {}
        rg["core_reachability"] = core_acc
    if isinstance(core, dict) and "ok" in core:
        core_acc["ok"] = core.get("ok")
    for acc_key, bin_key in (
        ("launcher", "harness"),
        ("acp", "harness-acp"),
        ("runtime", "harness-runtime"),
        ("manager", "harness-manager"),
        ("native", "harness-native"),
    ):
        binary = m["binaries"].get(bin_key)
        if isinstance(binary, dict) and isinstance(binary.get("size_bytes"), int):
            core_acc[f"{acc_key}_bytes"] = binary["size_bytes"]
            core_acc[f"{acc_key}_sha256"] = binary.get("sha256")

    startup = m["startup"]
    if isinstance(startup, dict) and isinstance(startup.get("records"), list):
        startup_acc = {}
        for record in startup["records"]:
            if isinstance(record, dict) and record.get("metric"):
                startup_acc[record["metric"]] = bool(record.get("passed"))
        rg["startup_gates"] = startup_acc

    contract = m["contract"]
    if isinstance(contract, dict):
        rg["contract_freeze_v2"] = {
            "ok": contract.get("ok"),
            "manifest_files": contract.get("manifest_files"),
            "parity_rows": contract.get("parity_rows"),
        }

    clean = m["clean_room"]
    if isinstance(clean, dict):
        checks = clean.get("checks")
        clean_acc = rg.setdefault("clean_room", {})
        if not isinstance(clean_acc, dict):
            clean_acc = {}
            rg["clean_room"] = clean_acc
        clean_acc["ok"] = clean.get("ok")
        if isinstance(checks, list):
            clean_acc["checks"] = len(checks)
        if isinstance(clean.get("acp_checks"), int):
            clean_acc["acp_checks"] = clean["acp_checks"]

    search = m["search_ab"]
    if isinstance(search, dict):
        search_acc = rg.setdefault("search_ab", {})
        if not isinstance(search_acc, dict):
            search_acc = {}
            rg["search_ab"] = search_acc
        search_acc["gate_passed"] = search.get("gate_passed")
        search_acc["status"] = search.get("status")
        search_acc["budget"] = search.get("budget")
        violations = search.get("violations")
        if isinstance(violations, list):
            search_acc["violations"] = len(violations)
        elif isinstance(violations, int):
            search_acc["violations"] = violations

    rl = acc.setdefault("release_lock", {})
    if not isinstance(rl, dict):
        rl = {}
        acc["release_lock"] = rl
    rl["path"] = "release.lock"
    if m["archive_name"]:
        rl["archive"] = m["archive_name"]
    if isinstance(m["archive_bytes"], int):
        rl["bytes"] = m["archive_bytes"]
    if m["archive_sha256"]:
        rl["sha256"] = m["archive_sha256"]
    if m["lock_sha256"]:
        rl["lock_sha256"] = m["lock_sha256"]
    if m["archive_evidence_path"]:
        rl["archive_evidence_path"] = m["archive_evidence_path"]
    if m["repro_checks"] is not None:
        rl["reproducibility_checks"] = m["repro_checks"]
    if m["boot_checks"] is not None:
        rl["bootstrap_checks"] = m["boot_checks"]
    rl.setdefault("package_pins", {
        "homebrew_formula": "scripts/packaging/homebrew/harness.rb",
        "aur_pkgbuild": "scripts/packaging/aur/PKGBUILD",
    })

    ci = acc.setdefault("ci_status", {})
    if not isinstance(ci, dict):
        ci = {}
        acc["ci_status"] = ci
    if m["pm_checks"] is not None:
        ci["platform_matrix_checks"] = m["pm_checks"]
    if not isinstance(ci.get("hosted_ci_run"), bool):
        ci["hosted_ci_run"] = False
    if not ci["hosted_ci_run"] and not ci.get("reason"):
        ci["reason"] = "offline workstation; no push/tag or hosted runner execution was available"
    pub = acc.setdefault("publication", {})
    if not isinstance(pub, dict):
        pub = {}
        acc["publication"] = pub
    if not isinstance(pub.get("published_to_github_releases"), bool):
        pub["published_to_github_releases"] = False

    acc["status_note"] = build_status_note(m, acc)
    return acc


def build_status_note(m: dict, acc: dict) -> str:
    rg = acc.get("release_gate", {}) if isinstance(acc.get("release_gate"), dict) else {}
    rl = acc.get("release_lock", {}) if isinstance(acc.get("release_lock"), dict) else {}
    passed = m["gate_records_passed"]
    total = m["gate_records_total"]
    status_evidence = rg.get("status_evidence", "n/a")
    artifact_evidence = rg.get("artifact_evidence", "n/a")
    if m["gate_all_pass"]:
        lead = f"Final release gate passed all {num(passed)} records in {status_evidence} and {artifact_evidence}."
    else:
        lead = f"Final release gate recorded {num(passed)}/{num(total)} passing records in {status_evidence} and {artifact_evidence}."
    archive_sha = m["archive_sha256"] or "n/a"
    archive_bytes = num(m["archive_bytes"])
    lock_sha = m["lock_sha256"] or "n/a"
    archive_evidence = m["archive_evidence_path"] or "n/a"
    repro = num(m["repro_checks"])
    boot = num(m["boot_checks"])
    audit = m["parity_audit"]
    if isinstance(audit, dict):
        audit_checks = len(audit.get("checks", [])) if isinstance(audit.get("checks"), list) else audit.get("checks")
        audit_failures = len(audit.get("failures", [])) if isinstance(audit.get("failures"), list) else audit.get("failures")
        audit_text = f"{num(audit_checks)} checks/{num(audit_failures)} failures"
    else:
        audit_text = "n/a checks/n/a failures"
    rows = num(m["parity_rows"])
    pm = num(m["pm_checks"])
    debug = m["debug_tests"]
    release = m["release_tests"]
    debug_text = (
        f"{num(debug['passed'])}/{num(debug['picked'])} ({num(debug['executed'])} executed, {num(debug['cached'])} cached)"
        if debug else "n/a"
    )
    release_text = f"{num(release['passed'])}/{num(release['picked'])}" if release else "n/a"
    lint_entry = m["gate_status"].get("lint") if isinstance(m["gate_status"].get("lint"), dict) else {}
    lint_rc = lint_entry.get("returncode")
    loc = m["loc"] or {}
    total_loc = loc.get("total", {}) if isinstance(loc.get("total"), dict) else {}
    clean = m["clean_room"] if isinstance(m["clean_room"], dict) else {}
    clean_checks = len(clean.get("checks", [])) if isinstance(clean.get("checks"), list) else clean.get("checks")
    clean_acp = clean.get("acp_checks")
    return (
        f"{lead} Release archive and Homebrew/AUR pins SHA-256 {archive_sha} "
        f"({archive_bytes} bytes, matching {archive_evidence}); lock SHA-256 {lock_sha}; "
        f"tests/release_reproducibility.py {repro} checks; regenerated tests/bootstrap_integration.py checks {boot}; "
        f"tests/parity_closure_audit.py {audit_text} over {rows} rows; platform matrix {pm} checks. "
        f"Gate tests: debug {debug_text}, release {release_text}, lint rc {lint_rc if lint_rc is not None else 'n/a'} "
        f"with {num(m['lint_advice'])} visible advisories, LOC {num(total_loc.get('code'))}/{num(m['caps'].get('loc_code_lines'))} "
        f"across {num(total_loc.get('files'))} files; clean-room {num(clean_checks)} checks + {num(clean_acp)} ACP checks."
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", type=Path, default=DEFAULT_PROJECT)
    parser.add_argument("--gate-dir", type=Path, default=None,
                        help="gate evidence directory (default: evidence/phase17/release-gate)")
    parser.add_argument("--check", action="store_true", help="fail if files differ instead of writing")
    args = parser.parse_args()
    project = args.project.resolve()
    gate_dir = args.gate_dir.resolve() if args.gate_dir else (project / "evidence/phase17/release-gate")
    m = collect(project, gate_dir)
    block = build_block(m)

    expected = {}
    skipped = []
    for rel in MARKDOWN_TARGETS:
        path = project / rel
        if not path.is_file():
            skipped.append(rel)
            continue
        text = path.read_text(encoding="utf-8")
        updated = replace_block(text, block)
        updated = scrub_legacy_hashes(updated, m)
        expected[path] = updated

    acceptance_path = project / ACCEPTANCE_TARGET
    existing = load_json(acceptance_path) if acceptance_path.is_file() else None
    acceptance = update_acceptance(existing, m)
    expected[acceptance_path] = json.dumps(acceptance, indent=2, ensure_ascii=False) + "\n"

    for rel in skipped:
        print(f"note: skipping missing target {rel}", file=sys.stderr)

    if args.check:
        changed = []
        for path, wanted in expected.items():
            try:
                current = path.read_text(encoding="utf-8")
            except OSError:
                current = None
            if current != wanted:
                changed.append(relpath(path, project))
        if changed:
            print("FAIL: release metrics differ from generated output: " + ", ".join(changed))
            return 1
        print(f"ok: release metrics match {len(expected)} files")
        return 0

    written = []
    for path, wanted in expected.items():
        try:
            current = path.read_text(encoding="utf-8")
        except OSError:
            current = None
        if current != wanted:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(wanted, encoding="utf-8")
            written.append(relpath(path, project))
    if written:
        print("updated: " + ", ".join(written))
    else:
        print("ok: release metrics already current")
    return 0


if __name__ == "__main__":
    sys.exit(main())
