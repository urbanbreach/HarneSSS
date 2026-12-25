#!/usr/bin/env python3
"""Reproduce all-tracked reference LOC from verified clean shallow clones."""
import json, os, subprocess, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REF = Path(os.environ.get("HARNES_REF_ROOT", "/tmp/harnes-refs"))
TOKEI = os.environ.get("TOKEI", "/tmp/harnes-tools/bin/tokei")
# The reference clone manifest lives outside the repository so local
# acquisitions are never encoded in source. Expected shape:
# {"refs": {"label": {"dir": "clone-directory", "commit": "40-hex"}}}
LOC_MANIFEST = Path(os.environ.get("HARNES_REF_LOC", REF / "refs-loc.json"))


def output(args, cwd):
    return subprocess.check_output(args, cwd=cwd, text=True)


def main():
    destination = Path(sys.argv[1] if len(sys.argv) > 1 else ROOT / "evidence/phase0/reference-loc.json")
    if not LOC_MANIFEST.exists():
        print(f"reference LOC manifest not configured: {LOC_MANIFEST}")
        return
    manifest = json.loads(LOC_MANIFEST.read_text())
    repositories = {}
    for name, spec in sorted(manifest.get("refs", {}).items()):
        expected = spec["commit"]
        repo = REF / "src" / spec["dir"]
        commit = output(["git", "rev-parse", "HEAD"], repo).strip()
        assert commit == expected, (name, commit, expected)
        assert not output(["git", "status", "--porcelain"], repo), f"{name}: dirty clone"
        tracked = set(output(["git", "ls-files"], repo).splitlines())
        report = json.loads(output([TOKEI, "--hidden", "--no-ignore", "-o", "json", name], repo.parent))
        total = report.pop("Total")
        counted = [entry["name"].split("/", 1)[1] for language in report.values()
                   for entry in language.get("reports", [])]
        assert set(counted) <= tracked, f"{name}: counted untracked paths"
        stats = {key: total[key] for key in ("code", "comments", "blanks")}
        stats.update(files=len(set(counted)), lines=sum(stats.values()))
        repositories[name] = {"commit": commit, "tracked_files": len(tracked),
                              "counted_paths": len(counted), "untracked_counted_paths": 0,
                              "all_tracked_source": stats}
    result = {"methodology": "Clean shallow clone at the recorded commit; git ls-files defines tracked paths. tokei --hidden --no-ignore counts recognized source; every counted path is verified to be tracked. All-tracked totals include tests and vendor files; no production subtotal or runtime-only ratio is claimed.",
              "tokei_version": output([TOKEI, "--version"], ROOT).strip(),
              "repositories": repositories}
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps({name: row["all_tracked_source"] for name, row in repositories.items()}, indent=2))


if __name__ == "__main__":
    main()
