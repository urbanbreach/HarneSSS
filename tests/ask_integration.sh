#!/bin/sh
set -eu

project=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
bin=${1:-"$project/harness"}
case $bin in
    /*) ;;
    *) bin=$(CDPATH= cd -- "$(dirname -- "$bin")" && pwd -P)/$(basename -- "$bin") ;;
esac
tmp=$(mktemp -d "${TMPDIR:-/tmp}/harnes-ask-test.XXXXXX")
envroot=$(mktemp -d "${TMPDIR:-/tmp}/harnes-ask-env.XXXXXX")
trap 'rm -rf "$tmp" "$envroot"' EXIT HUP INT TERM
printf 'MIT\n' > "$tmp/LICENSE"
mkdir -p "$envroot/home" "$envroot/config" "$envroot/state" "$envroot/data"
export HOME="$envroot/home" XDG_CONFIG_HOME="$envroot/config" XDG_STATE_HOME="$envroot/state" XDG_DATA_HOME="$envroot/data"
unset HARNESS_PROVIDER HARNESS_OPENAI_API_KEY HARNESS_OPENAI_MODEL HARNESS_OPENAI_BASE_URL HARNESS_ANTHROPIC_API_KEY HARNESS_ANTHROPIC_MODEL HARNESS_ANTHROPIC_BASE_URL HARNESS_RUNTIME_API_KEY HARNESS_AGENT_DIR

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
(cd "$tmp" && PWD="$tmp" env -u HARNESS_OPENAI_API_KEY HARNESS_OPENAI_MODEL=test-model "$bin" ask --json inspect) > "$tmp/config-out" 2> "$tmp/config-err"
config_rc=$?
(cd "$tmp" && PWD="$tmp" HARNESS_PROVIDER=invalid "$bin" ask --json inspect) > "$tmp/provider-out" 2> "$tmp/provider-err"
provider_rc=$?
(cd "$tmp" && PWD="$tmp" env -u HARNESS_ANTHROPIC_API_KEY HARNESS_ANTHROPIC_MODEL=test-model HARNESS_PROVIDER=anthropic "$bin" ask --json inspect) > "$tmp/anthropic-out" 2> "$tmp/anthropic-err"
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
grep -q 'a valid API key is required' "$tmp/config-err"
grep -q 'unsupported provider' "$tmp/provider-err"
grep -q 'a valid API key is required' "$tmp/anthropic-err"
printf 'ok: ask --json fake round trip, usage, provider selection, and missing configuration\n'

# Phase 8: text print mode, piped stdin, @file attachments, top-level flag
# routing, session metadata, session-dir, --name, --continue, and --fork.
iso="$tmp/iso"
mkdir -p "$iso/home" "$iso/config" "$iso/state" "$iso/data" "$iso/ws"
printf 'hello attach\n' > "$iso/ws/note.txt"
printf 'MIT\n' > "$iso/ws/LICENSE"
run_iso() {
    HOME="$iso/home" XDG_CONFIG_HOME="$iso/config" XDG_STATE_HOME="$iso/state" XDG_DATA_HOME="$iso/data" "$@"
}
print_out=$(cd "$iso/ws" && run_iso "$bin" ask --print --fake inspect)
[ "$print_out" = "Done" ]
top_out=$(cd "$iso/ws" && run_iso "$bin" --fake --print inspect)
[ "$top_out" = "Done" ]
attach_out=$(cd "$iso/ws" && run_iso "$bin" ask --fake --print @note.txt inspect)
[ "$attach_out" = "Done" ]
stdin_out=$(cd "$iso/ws" && printf 'piped prompt\n' | run_iso "$bin" ask --fake --print inspect)
[ "$stdin_out" = "Done" ]
set +e
(cd "$iso/ws" && run_iso "$bin" ask --fake --print @missing.txt inspect) > "$iso/missing-out" 2> "$iso/missing-err"
attach_rc=$?
(cd "$iso/ws" && run_iso "$bin" ask --fake --thinking invalid inspect) > "$iso/bad-think-out" 2> "$iso/bad-think-err"
think_rc=$?
set -e
[ "$attach_rc" -eq 2 ] && [ ! -s "$iso/missing-out" ]
[ "$think_rc" -eq 2 ] && [ ! -s "$iso/bad-think-out" ]
set +e
(cd "$iso/ws" && env -u HARNESS_OPENAI_API_KEY -u HARNESS_OPENAI_MODEL -u HARNESS_PROVIDER \
    HOME="$iso/home" XDG_CONFIG_HOME="$iso/config" XDG_STATE_HOME="$iso/state" XDG_DATA_HOME="$iso/data" \
    "$bin" ask --print inspect) > "$iso/error-out" 2> "$iso/error-err"
error_rc=$?
set -e
[ "$error_rc" -eq 1 ] && [ ! -s "$iso/error-out" ]
grep -q 'a valid model is required' "$iso/error-err"
mode_json=$(cd "$iso/ws" && run_iso "$bin" ask --mode json --fake inspect)
printf '%s' "$mode_json" | grep -q '"event":"done","text":"Done"'
mode_text=$(cd "$iso/ws" && run_iso "$bin" ask --mode text --fake inspect)
[ "$mode_text" = "Done" ]
run_iso sh -c 'cd "$1" && shift && exec "$@"' sh "$iso/ws" \
    "$bin" ask --json --fake --name "Named Session" --session-dir "$iso/sessions" inspect > "$iso/session-out"
grep -q '"event":"done"' "$iso/session-out"
meta=$(cat "$iso/sessions"/*/meta.json)
printf '%s' "$meta" | grep -q '"cwd":"' || exit 1
printf '%s' "$meta" | grep -q '"name":"Named Session"' || exit 1
cont_out=$(run_iso sh -c 'cd "$1" && shift && exec "$@"' sh "$iso/ws" \
    "$bin" ask --fake --print --continue --session-dir "$iso/sessions" inspect)
[ "$cont_out" = "Done" ]
fork_out=$(run_iso sh -c 'cd "$1" && shift && exec "$@"' sh "$iso/ws" \
    "$bin" ask --fake --print --fork "$(basename "$iso/sessions"/*)" --session-id forked --session-dir "$iso/sessions" inspect)
[ "$fork_out" = "Done" ]
grep -q '"parent":"' "$iso/sessions/forked/branch.json"
path_out=$(run_iso sh -c 'cd "$1" && shift && exec "$@"' sh "$iso/ws" \
    "$bin" ask --fake --print --session "$iso/sessions/forked" inspect)
[ "$path_out" = "Done" ]
resume_named=$(run_iso sh -c 'cd "$1" && shift && exec "$@"' sh "$iso/ws" \
    "$bin" ask --fake --print --resume --session forked --session-dir "$iso/sessions" inspect)
[ "$resume_named" = "Done" ]
printf 'ok: print/stdin/@file/top-level routing/session metadata/continue/fork/path/resume\n'
