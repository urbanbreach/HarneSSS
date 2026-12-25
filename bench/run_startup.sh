#!/bin/sh
set -eu

project=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
out=${1:-"$project/evidence/startup"}
reps=${2:-30}
ref=${HARNES_REF_ROOT:-/tmp/harnes-refs}
refs_json=${HARNES_REFS_JSON:-"$ref/refs.json"}

if [ -f "$refs_json" ]; then
    python3 - "$refs_json" <<'PY'
import json, os, sys
manifest = json.load(open(sys.argv[1], encoding="utf-8"))
missing = []
for item in manifest.get("refs", []):
    path = item.get("path", "")
    if not path or not os.access(path, os.X_OK):
        missing.append(f"{item.get('name', '?')}: {path or '<missing path>'}")
if missing:
    sys.stderr.write("missing or non-executable reference entries in manifest:\n")
    for line in missing:
        sys.stderr.write(f"  {line}\n")
    raise SystemExit(1)
PY
else
    echo "reference manifest not found at $refs_json; benchmarking HarneSSS only" >&2
fi

mkdir -p "$ref" "$out"

# Build flags are defined once here and passed to compare.py, which records
# them verbatim in run-metadata.json.
runner_cc=${CC:-cc}
runner_cflags="-O2 -Wall -Wextra"
harness_build_flags="--lto thin --opt 3 harness.app.main"
test_cmd="blood test"

# Intentional word splitting of the flag variables.
# shellcheck disable=SC2086
"$runner_cc" $runner_cflags -o "$ref/runner" "$project/bench/runner.c"
cd "$project"
# shellcheck disable=SC2086
$test_cmd
# shellcheck disable=SC2086
blood build $harness_build_flags -o harness
HARNES_REF_ROOT="$ref" \
HARNES_REFS_JSON="$refs_json" \
HARNES_RUNNER="$ref/runner" \
HARNES_RESULTS="$out" \
HARNES_BIN="$project/harness" \
HARNES_TEST_CMD="$test_cmd" \
HARNES_HARNESS_BUILD_FLAGS="$harness_build_flags" \
HARNES_RUNNER_CC="$runner_cc" \
HARNES_RUNNER_CFLAGS="$runner_cflags" \
    python3 "$project/bench/compare.py" "$reps"
