#!/bin/sh
set -eu

project=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
output=${1:-"$project/evidence/phase0/sidecar.json"}
repetitions=${2:-30}
build=$(mktemp -d "${TMPDIR:-/tmp}/harnes-sidecar.XXXXXX")
trap 'rm -rf "$build"' EXIT HUP INT TERM

cd "$project"
mkdir -p "$(dirname -- "$output")"
tests/sidecar_integration.sh "$build" > "${output%.json}-integration.log"
python3 bench/sidecar.py \
    --echo "$build/echo" \
    --bench "$build/bench" \
    --output "$output" \
    --repetitions "$repetitions" \
    --calls 1000
