#!/usr/bin/env python3
"""Fresh release-closure audit for the parity manifest and gate evidence.

Usage:
  python3 tests/parity_closure_audit.py --project . --output evidence/phase17/parity-closure-audit.json
"""
import argparse
import hashlib
import json
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
DEFAULT_PROJECT = HERE.parent


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--project", type=Path, default=DEFAULT_PROJECT)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    project = args.project.resolve()
    checks = []
    failures = []

    def check(name, condition, detail=None):
        if condition:
            checks.append(name)
            print(f"ok: {name}")
        else:
            failures.append({"name": name, "detail": detail})
            print(f"FAIL: {name}: {detail!r}")

    manifest = json.loads((project / "docs/parity.json").read_text())
    rows = manifest.get("rows", [])
    statuses = {}
    for row in rows:
        statuses[row.get("status")] = statuses.get(row.get("status"), 0) + 1
    check("parity manifest has 139 rows", len(rows) == 139, len(rows))
    external_ids = {row.get("id") for row in rows if row.get("status") == "external"}
    expected_external = {
        "platform.linux-arm64", "platform.macos-arm64", "platform.windows",
        "platform.termux", "platform.build-ci-matrix",
        "release.artifacts-acceptance", "release.parity-closure",
    }
    check("parity statuses are complete or explicitly external",
          statuses == {"complete": len(rows) - len(expected_external), "external": len(expected_external)}
          and external_ids == expected_external, statuses)
    check("every parity row has verification items",
          all(isinstance(row.get("verification"), list) and len(row["verification"]) > 0 for row in rows),
          [row.get("id") for row in rows if not row.get("verification")])
    check("every parity row records notes/evidence",
          all(isinstance(row.get("notes"), str) and row["notes"].strip() for row in rows),
          [row.get("id") for row in rows if not row.get("notes")])
    missing_evidence = []
    required_evidence = [
        "evidence/phase17/performance-audit.md",
        "evidence/phase17/performance/scorecard/scorecard.json",
        "evidence/phase17/performance/loc.json",
        "evidence/phase17/performance/optional-components.json",
        "evidence/phase17/release-acceptance.json",
        "evidence/phase17/release-gate/logs/gate-status.json",
        "evidence/phase17/release-gate/release-bundle.json",
        "evidence/phase17/release-gate/startup/gates.json",
        "evidence/phase17/release-gate/clean-room/clean-room.json",
        "evidence/phase17/release-gate/contract-freeze.json",
        "evidence/phase17/naming-audit.md",
        "evidence/phase17/fuzz-robustness.md",
        "evidence/phase17/release-archive.md",
        "evidence/phase16/arm64-clean-room.json",
        "evidence/phase16/arm64-release.lock",
        "evidence/phase16/platform-matrix.json",
        "evidence/phase16/release-reproducibility.json",
        "evidence/phase16/clean-room-install.json",
        "evidence/phase16/platform-and-update.md",
    ]
    for rel in required_evidence:
        if not (project / rel).is_file():
            missing_evidence.append(rel)
    check("required phase16/17 evidence files exist", not missing_evidence, missing_evidence)

    parity_md = (project / "docs/parity.md").read_text()
    expected_summary = (
        f"{len(rows)} rows: {statuses.get('complete', 0)} `complete`, "
        f"{statuses.get('in_progress', 0)} `in_progress`, "
        f"{statuses.get('pending', 0)} `pending`, and "
        f"{statuses.get('external', 0)} `external`"
    )
    check("parity markdown summary reports complete plus external rows",
          expected_summary in parity_md, expected_summary)
    check("parity markdown mirrors every row id",
          all(f"`{row['id']}`" in parity_md for row in rows))
    check("parity markdown has no pending/in_progress row statuses",
          "| pending |" not in parity_md and "| in_progress |" not in parity_md)
    check("parity markdown marks every external row",
          all(f"| `{row_id}` |" in parity_md for row_id in expected_external)
          and sum(1 for line in parity_md.splitlines() if line.startswith("| `") and line.rstrip().endswith("| external |")) == len(expected_external))

    contracts = subprocess.run(
        [sys.executable, str(project / "evidence/phase8/contract-freeze/verify-contracts-v2.py"),
         "--project", str(project)],
        capture_output=True, text=True)
    check("contracts-v2 verifier passes", contracts.returncode == 0, contracts.stdout[-400:] + contracts.stderr[-400:])

    inventory = subprocess.run(
        [sys.executable, str(project / "tests/parity_surface_inventory.py"), str(project / "harness")],
        cwd=project, capture_output=True, text=True)
    check("parity surface inventory passes", inventory.returncode == 0,
          inventory.stdout[-500:] + inventory.stderr[-500:])

    gate = json.loads((project / "evidence/phase17/release-gate/logs/gate-status.json").read_text())
    bad_gate = [name for name, record in gate.items() if record.get("returncode") != 0]
    passing_gate = len(gate) - len(bad_gate)
    acceptance = json.loads((project / "evidence/phase17/release-acceptance.json").read_text())
    acceptance_gate = acceptance.get("release_gate", {})
    check("release gate records passing entries", len(gate) > 0 and not bad_gate,
          {"count": len(gate), "bad": bad_gate})
    check("acceptance release-gate record count matches gate-status exactly",
          acceptance_gate.get("records_total") == len(gate)
          and acceptance_gate.get("records_passed") == passing_gate
          and acceptance_gate.get("returncode") == 0,
          {"acceptance_total": acceptance_gate.get("records_total"),
           "acceptance_passed": acceptance_gate.get("records_passed"),
           "gate_total": len(gate), "gate_passed": passing_gate})
    startup = json.loads((project / "evidence/phase17/release-gate/startup/gates.json").read_text())
    check("startup gates pass", startup.get("ok") is True, startup.get("ok"))
    release_bundle = json.loads((project / "evidence/phase17/release-gate/release-bundle.json").read_text())
    lock = {}
    for line in (project / "release.lock").read_text().splitlines():
        if "=" in line and not line.lstrip().startswith("#"):
            k, v = line.split("=", 1)
            lock[k] = v
    check("release bundle matches release.lock",
          release_bundle.get("sha256") == lock.get("sha256")
          and release_bundle.get("archive") == lock.get("archive"),
          {"bundle": release_bundle, "lock": lock})
    archive_path = project / "evidence/phase17/release-gate/release" / lock["archive"]
    archive_present = archive_path.is_file()
    check("release archive metadata matches lock and local artifact when present",
          (not archive_present)
          or hashlib.sha256(archive_path.read_bytes()).hexdigest() == lock["sha256"],
          {"path": str(archive_path), "present": archive_present,
           "expected": lock["sha256"]})
    formula = (project / "scripts/packaging/homebrew/harness.rb").read_text()
    pkgbuild = (project / "scripts/packaging/aur/PKGBUILD").read_text()
    check("Homebrew and AUR templates pin final release digest",
          f'sha256 "{lock["sha256"]}"' in formula and f"sha256sums=('{lock['sha256']}')" in pkgbuild)
    clean = json.loads((project / "evidence/phase17/release-gate/clean-room/clean-room.json").read_text())
    check("clean-room proof passes", clean.get("ok") is True and len(clean.get("checks", [])) >= 50,
          {"ok": clean.get("ok"), "checks": len(clean.get("checks", []))})
    acceptance_lock = acceptance.get("release_lock", {})
    check("acceptance release lock matches release.lock and release bundle",
          acceptance_lock.get("archive") == lock.get("archive")
          and acceptance_lock.get("bytes") == release_bundle.get("bytes")
          and acceptance_lock.get("sha256") == lock.get("sha256")
          and acceptance_lock.get("lock_sha256") == hashlib.sha256(
              (project / "release.lock").read_bytes()).hexdigest(),
          {"acceptance": acceptance_lock, "bundle": release_bundle, "lock": lock})
    ci_status = acceptance.get("ci_status", {})
    publication = acceptance.get("publication", {})
    hosted_ci = ci_status.get("hosted_ci_run")
    published = publication.get("published_to_github_releases")
    check("release acceptance record supports local gate plus optional hosted CI/publication",
          acceptance_gate.get("returncode") == 0
          and isinstance(hosted_ci, bool)
          and isinstance(published, bool)
          and (hosted_ci or bool(ci_status.get("reason")))
          and (published or bool(publication.get("reason"))),
          {"hosted_ci_run": hosted_ci, "published": published,
           "ci_reason": ci_status.get("reason"), "publication_reason": publication.get("reason")})
    report = {
        "ok": not failures,
        "rows": len(rows),
        "statuses": statuses,
        "checks": checks,
        "failures": failures,
        "release_archive": {
            "path": lock.get("url", str(archive_path.relative_to(project))),
            "sha256": lock["sha256"],
            "bytes": release_bundle.get("bytes", 0) if isinstance(release_bundle, dict) else 0,
            "local_present": archive_present,
        },
        "external_gaps": acceptance.get("ci_status", {}),
    }
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, indent=2) + "\n")
    print(f"summary: {len(checks)} checks, {len(failures)} failures")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
