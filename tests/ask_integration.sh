#!/bin/sh
set -eu

project=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
bin=${1:-"$project/harness"}
case $bin in
    /*) ;;
    *) bin=$(CDPATH= cd -- "$(dirname -- "$bin")" && pwd -P)/$(basename -- "$bin") ;;
esac
tmp=$(mktemp -d "${TMPDIR:-/tmp}/harnes-ask-test.XXXXXX")
trap 'rm -rf "$tmp"' EXIT HUP INT TERM
printf 'MIT\n' > "$tmp/LICENSE"

set +e
(cd "$tmp" && PWD="/not-the-workspace" "$bin" ask --json --fake inspect) > "$tmp/out" 2> "$tmp/err"
rc=$?
set -e
[ "$rc" -eq 0 ]
[ ! -s "$tmp/err" ]
OUT="$tmp/out" python3 - <<'PY'
import json
import os
from pathlib import Path
rows = [json.loads(line) for line in Path(os.environ["OUT"]).read_text().splitlines()]
assert rows == [
    {"event": "text", "delta": "Reading"},
    {"event": "tool_result", "name": "read_file", "content": "MIT\n"},
    {"event": "text", "delta": "Done"},
    {"event": "done", "text": "Done"},
], rows
PY

set +e
(cd "$tmp" && PWD="$tmp" "$bin" ask --json --fake) > "$tmp/usage-out" 2> "$tmp/usage-err"
usage_rc=$?
(cd "$tmp" && PWD="$tmp" env -u HARNESS_OPENAI_API_KEY -u HARNESS_OPENAI_MODEL "$bin" ask --json inspect) > "$tmp/config-out" 2> "$tmp/config-err"
config_rc=$?
(cd "$tmp" && PWD="$tmp" HARNESS_PROVIDER=invalid "$bin" ask --json inspect) > "$tmp/provider-out" 2> "$tmp/provider-err"
provider_rc=$?
(cd "$tmp" && PWD="$tmp" env -u HARNESS_ANTHROPIC_API_KEY -u HARNESS_ANTHROPIC_MODEL HARNESS_PROVIDER=anthropic "$bin" ask --json inspect) > "$tmp/anthropic-out" 2> "$tmp/anthropic-err"
anthropic_rc=$?
set -e
[ "$usage_rc" -eq 2 ]
[ "$config_rc" -eq 1 ]
[ "$provider_rc" -eq 1 ]
[ "$anthropic_rc" -eq 1 ]
[ ! -s "$tmp/usage-out" ]
[ ! -s "$tmp/config-out" ]
[ ! -s "$tmp/provider-out" ]
[ ! -s "$tmp/anthropic-out" ]
grep -q '^usage: harness ask --json' "$tmp/usage-err"
grep -q 'HARNESS_OPENAI_API_KEY is required' "$tmp/config-err"
grep -q 'HARNESS_PROVIDER must be openai or anthropic' "$tmp/provider-err"
grep -q 'HARNESS_ANTHROPIC_API_KEY is required' "$tmp/anthropic-err"
printf 'ok: ask --json fake round trip, usage, provider selection, and missing configuration\n'
