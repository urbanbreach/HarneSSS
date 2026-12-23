#!/bin/sh
set -eu

project=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
out=${1:-"$project/evidence/startup"}
reps=${2:-30}
ref=${HARNES_REF_ROOT:-/tmp/harnes-refs}

for executable in \
    "$ref/bin/R1/R1" \
    "$ref/bin/R2" \
    "$ref/bin/R4/R4-x86_64-unknown-linux-musl" \
    "$ref/bin/R5/R5" \
    "$ref/bin/R6/R6" \
    /usr/bin/R3
do
    if [ ! -x "$executable" ]; then
        echo "missing reference executable: $executable" >&2
        echo "see evidence/phase0/reference-manifest.json for verified acquisition commands" >&2
        exit 1
    fi
done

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
HARNES_RUNNER="$ref/runner" \
HARNES_RESULTS="$out" \
HARNES_BIN="$project/harness" \
HARNES_TEST_CMD="$test_cmd" \
HARNES_HARNESS_BUILD_FLAGS="$harness_build_flags" \
HARNES_RUNNER_CC="$runner_cc" \
HARNES_RUNNER_CFLAGS="$runner_cflags" \
    python3 "$project/bench/compare.py" "$reps"
