#!/bin/sh
# Rebuild the deterministic release archive from the currently built binaries,
# update release.lock sha256 plus the Homebrew/AUR digest pins, and optionally
# verify the result with tests/release_reproducibility.py.
#
# Usage:
#   scripts/update_release_pin.sh [--project DIR] [--archive OUT.tar.gz] [--verify]
#
# Run after building the release binaries and before bench/gates.sh when binary
# bytes changed (gates.sh intentionally fails closed on a release.lock digest
# mismatch).
set -eu

project=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
verify=0
archive_out=""

usage() {
    cat >&2 <<'EOF'
usage: scripts/update_release_pin.sh [--project DIR] [--archive OUT.tar.gz] [--verify]
EOF
}

while [ "$#" -gt 0 ]; do
    case "$1" in
        --project)
            [ "$#" -ge 2 ] || { usage; exit 2; }
            project=$2
            shift 2
            ;;
        --archive)
            [ "$#" -ge 2 ] || { usage; exit 2; }
            archive_out=$2
            shift 2
            ;;
        --verify)
            verify=1
            shift
            ;;
        -h|--help)
            usage
            exit 0
            ;;
        *)
            printf 'update_release_pin: unknown argument: %s\n' "$1" >&2
            usage
            exit 2
            ;;
    esac
done

project=$(CDPATH= cd -- "$project" && pwd)
cd "$project"

lock="$project/release.lock"
formula="$project/scripts/packaging/homebrew/harness.rb"
pkgbuild="$project/scripts/packaging/aur/PKGBUILD"
for required in "$lock" "$formula" "$pkgbuild" "$project/bench/release_bundle.sh"; do
    [ -f "$required" ] || { printf 'update_release_pin: missing required file: %s\n' "$required" >&2; exit 1; }
done

version=$(sed -n 's/^version=//p' "$lock")
platform=$(sed -n 's/^platform=//p' "$lock")
archive_name=$(sed -n 's/^archive=//p' "$lock")
if [ -z "$version" ] || [ -z "$platform" ] || [ -z "$archive_name" ]; then
    printf 'update_release_pin: release.lock must pin version=, platform=, and archive=\n' >&2
    exit 1
fi
expected_archive="harness-${version}-${platform}.tar.gz"
if [ "$archive_name" != "$expected_archive" ]; then
    printf 'update_release_pin: release.lock archive %s does not match %s\n' "$archive_name" "$expected_archive" >&2
    exit 1
fi

tmp=$(mktemp -d "${TMPDIR:-/tmp}/harness-update-pin.XXXXXX")
trap 'rm -rf "$tmp"' EXIT HUP INT TERM
built="$tmp/$archive_name"
sh "$project/bench/release_bundle.sh" "$built" >/dev/null
sha=$(sha256sum "$built" | cut -d' ' -f1)
bytes=$(stat -c %s "$built")

python3 - "$lock" "$formula" "$pkgbuild" "$sha" <<'PY'
import re
import sys
from pathlib import Path

lock_path, formula_path, pkgbuild_path, sha = (Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3]), sys.argv[4])
if not re.fullmatch(r"[0-9a-f]{64}", sha):
    raise SystemExit(f"invalid archive sha256: {sha}")

def write_atomic(path: Path, text: str) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)

lock_text = lock_path.read_text(encoding="utf-8")
lock_lines = lock_text.splitlines()
matches = [i for i, line in enumerate(lock_lines) if line.startswith("sha256=")]
if len(matches) != 1:
    raise SystemExit(f"release.lock must contain exactly one sha256= line, found {len(matches)}")
lock_lines[matches[0]] = f"sha256={sha}"
write_atomic(lock_path, "\n".join(lock_lines) + "\n")

formula_text = formula_path.read_text(encoding="utf-8")
formula_updated, formula_count = re.subn(r'(?m)^([ \t]*sha256[ \t]+")[0-9a-f]{64}(")$', rf'\g<1>{sha}\g<2>', formula_text)
if formula_count != 1:
    raise SystemExit(f"Homebrew formula must contain exactly one sha256 pin, found {formula_count}")
write_atomic(formula_path, formula_updated)

pkgbuild_text = pkgbuild_path.read_text(encoding="utf-8")
pkgbuild_updated, pkgbuild_count = re.subn(r"(?m)^(sha256sums=\(')[0-9a-f]{64}('\))$", rf'\g<1>{sha}\g<2>', pkgbuild_text)
if pkgbuild_count != 1:
    raise SystemExit(f"AUR PKGBUILD must contain exactly one sha256sums pin, found {pkgbuild_count}")
write_atomic(pkgbuild_path, pkgbuild_updated)
PY

if [ -n "$archive_out" ]; then
    mkdir -p "$(dirname -- "$archive_out")"
    cp "$built" "$archive_out"
    printf 'archive: %s\n' "$archive_out"
fi

printf 'updated release pin: %s (%s bytes, sha256 %s)\n' "$archive_name" "$bytes" "$sha"
printf 'updated: %s, %s, %s\n' "$lock" "$formula" "$pkgbuild"

if [ "$verify" -eq 1 ]; then
    python3 "$project/tests/release_reproducibility.py" --project "$project"
fi
