#!/bin/sh
set -eu
project=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
out=${1:-"$project/evidence/phase1"}
mkdir -p "$out/logs"
rm -f "$out/logs/gate-status.json" "$out/binary.json" "$out/loc.json" "$out/core-reachability.json" "$out/manager-binary.json" "$out/bimg-binary.json" "$out/runtime-binary.json" "$out/acp-binary.json" "$out/native-binary.json" "$out/find-binary.json" "$out/find-fd-binary.json" "$out/json-binary.json" "$out/json-jq-binary.json" "$out/pick-binary.json" "$out/pick-fzf-binary.json" "$out/diff-binary.json" "$out/web-binary.json" "$out/echo-binary.json" \
    "$out/search-core.json" "$out/search-native.json" "$out/search-modular.json" "$out/search-benchmark.json" "$out/search-ab.json" \
    "$out/web-conformance.json" "$out/web-modular.json" "$out/web-benchmark.json" "$out/installer-integration.json" "$out/runtime-integration.json" "$out/acp-integration.json" "$out/capability-tools-integration.json" \
    "$out/find-conformance.json" "$out/find-modular.json" "$out/find-benchmark.json" \
    "$out/json-conformance.json" "$out/json-modular.json" "$out/json-sweep.json" "$out/json-benchmark.json" \
    "$out/pick-conformance.json" "$out/pick-modular.json" "$out/pick-benchmark.json" \
    "$out/diff-conformance.json" "$out/diff-modular.json" "$out/diff-benchmark.json"
rm -f "$out/startup/gates.json" "$out/startup/summary.json" "$out/contract-freeze.json"
rm -rf "$out/clean-room"
cd "$project"
plugin_dir=$(mktemp -d "${TMPDIR:-/tmp}/harnes-gate-plugin.XXXXXX")
trap 'rm -rf "$plugin_dir"' EXIT HUP INT TERM
# Static musl release binaries remove dynamic-loader startup cost. The
# pinned musl 1.2.6 sysroot is fetched/built once and reused; the manager is
# intentionally glibc dynamic so the extension_integration LD_PRELOAD swap
# interposer can verify snapshot installation.
musl_root=${BLOOD_MUSL_SYSROOT:-"${XDG_CACHE_HOME:-${HOME:-/tmp}/.cache}/harness-musl-sysroot"}
BLOOD_MUSL_SYSROOT=$(sh scripts/fetch_musl_sysroot.sh "$musl_root")
export BLOOD_MUSL_SYSROOT
run() {
    name=$1
    shift
    if "$@" > "$out/logs/$name.log" 2>&1; then
        printf 'ok: %s\n' "$name"
    else
        rc=$?
        cat "$out/logs/$name.log" >&2
        exit "$rc"
    fi
}
run check blood check --all-errors
run lint blood lint
run test-debug blood test --timeout 20
run test-release blood test --release --timeout 20 --skip-tag vm
run extension-flags-tests blood test app/extension_flags_tests.blood --timeout 20
run extension-events-tests blood test app/extension_events_tests.blood --timeout 20
run extension-extras-ui-tests blood test app/ui/extension_extras_tests.blood --timeout 20
run build blood build --target x86_64-unknown-linux-musl --lto full --opt z harness.app.main -o harness
run manager-build blood build --lto full --opt z harness.manager.main -o harness-manager
run runtime-build blood build --target x86_64-unknown-linux-musl --lto full --opt z harness.runtime.main -o harness-runtime
run acp-build blood build --target x86_64-unknown-linux-musl --lto full --opt z harness.acp.main -o harness-acp
run bimg-build blood build --target x86_64-unknown-linux-musl --lto full --opt z bimgcodec.main -o harness-bimg
run rpc-build blood build --target x86_64-unknown-linux-musl --lto full --opt z harness.rpcbox.main -o harness-rpc
run codemode-build blood build --target x86_64-unknown-linux-musl --lto full --opt z harness.codemode.main -o harness-codemode
run tool-build blood build --target x86_64-unknown-linux-musl --lto full --opt z harness.toolbox.main -o harness-tool
run tool-echo-build blood build --target x86_64-unknown-linux-musl --lto full --opt z harness.plugin_tools.main -o harness-tool-echo
run command-echo-build blood build --target x86_64-unknown-linux-musl --lto full --opt z harness.plugin_commands.main -o harness-command-echo
run sdk-demo-build blood build --target x86_64-unknown-linux-musl --lto full --opt z harness.sdk_demo.main -o harness-sdk-demo
run native-build blood build --lto full --opt z harness.native.main -o harness-native
run find-build blood build --target x86_64-unknown-linux-musl --lto full --opt z harness.find.main -o harness-find
run find-fd-build blood build --target x86_64-unknown-linux-musl --lto full --opt z harness.find_fd.main -o harness-find-fd
run json-build blood build --target x86_64-unknown-linux-musl --lto full --opt z harness.json.main -o harness-json
run json-jq-build blood build --target x86_64-unknown-linux-musl --lto full --opt z harness.json_jq.main -o harness-json-jq
run pick-build blood build --target x86_64-unknown-linux-musl --lto full --opt z harness.pick.main -o harness-pick
run pick-fzf-build blood build --target x86_64-unknown-linux-musl --lto full --opt z harness.pick_fzf.main -o harness-pick-fzf
run diff-build blood build --target x86_64-unknown-linux-musl --lto full --opt z harness.diff.main -o harness-diff
run web-build blood build --target x86_64-unknown-linux-musl --lto full --opt z harness.web_search.main -o harness-web-search
run echo-build blood build --target x86_64-unknown-linux-musl --lto full --opt z harness.plugin_echo.main -o harness-echo
archive_name=$(sed -n 's/^archive=//p' release.lock)
expected_sha=$(sed -n 's/^sha256=//p' release.lock)
if [ -z "$archive_name" ] || [ -z "$expected_sha" ]; then
    printf 'release.lock must pin archive= and sha256=\n' >&2
    exit 1
fi
mkdir -p "$out/release"
run release-bundle bench/release_bundle.sh "$out/release/$archive_name"
actual_sha=$(sha256sum "$out/release/$archive_name" | cut -d' ' -f1)
if [ "$actual_sha" != "$expected_sha" ]; then
    printf 'release archive sha256 mismatch: got %s expected %s\n' "$actual_sha" "$expected_sha" >&2
    exit 1
fi
printf '{\n  "archive": "%s",\n  "sha256": "%s",\n  "bytes": %s\n}\n' "$archive_name" "$actual_sha" "$(stat -c %s "$out/release/$archive_name")" > "$out/release-bundle.json"
run bootstrap-integration python3 tests/bootstrap_integration.py --project "$project" --archive "$out/release/$archive_name" --lock release.lock --output "$out/bootstrap-integration.json"
version=$(blood --version)
bimg_size=$(stat -c %s harness-bimg)
bimg_sha=$(sha256sum harness-bimg | cut -d' ' -f1)
printf '{\n  "path": "harness-bimg",\n  "size_bytes": %s,\n  "sha256": "%s",\n  "build_command": "blood build --target x86_64-unknown-linux-musl --lto full --opt z bimgcodec.main -o harness-bimg",\n  "blood_version": "%s"\n}\n' "$bimg_size" "$bimg_sha" "$version" > "$out/bimg-binary.json"
manager_size=$(stat -c %s harness-manager)
manager_sha=$(sha256sum harness-manager | cut -d' ' -f1)
printf '{\n  "path": "harness-manager",\n  "size_bytes": %s,\n  "sha256": "%s",\n  "build_command": "blood build --lto full --opt z harness.manager.main -o harness-manager",\n  "blood_version": "%s"\n}\n' "$manager_size" "$manager_sha" "$version" > "$out/manager-binary.json"
runtime_size=$(stat -c %s harness-runtime)
# Runtime ceiling re-baselined to 5 MiB for the kernel command sandbox,
# cooperative fleet/race/subagent engine, and shared agent runtime increment
# (see docs/decisions.md); launcher keeps the 2 MiB ceiling and ACP keeps 2.5 MiB.
if [ "$runtime_size" -gt 5242880 ]; then
    printf 'runtime binary exceeds 5 MiB: %s bytes\n' "$runtime_size" >&2
    exit 1
fi
runtime_sha=$(sha256sum harness-runtime | cut -d' ' -f1)
printf '{\n  "path": "harness-runtime",\n  "size_bytes": %s,\n  "sha256": "%s",\n  "build_command": "blood build --target x86_64-unknown-linux-musl --lto full --opt z harness.runtime.main -o harness-runtime",\n  "blood_version": "%s"\n}\n' "$runtime_size" "$runtime_sha" "$version" > "$out/runtime-binary.json"
acp_size=$(stat -c %s harness-acp)
if [ "$acp_size" -gt 2621440 ]; then
    printf 'acp binary exceeds 2.5 MiB: %s bytes\n' "$acp_size" >&2
    exit 1
fi
acp_sha=$(sha256sum harness-acp | cut -d' ' -f1)
printf '{\n  "path": "harness-acp",\n  "size_bytes": %s,\n  "sha256": "%s",\n  "build_command": "blood build --target x86_64-unknown-linux-musl --lto full --opt z harness.acp.main -o harness-acp",\n  "blood_version": "%s"\n}\n' "$acp_size" "$acp_sha" "$version" > "$out/acp-binary.json"
native_size=$(stat -c %s harness-native)
native_sha=$(sha256sum harness-native | cut -d' ' -f1)
printf '{\n  "path": "harness-native",\n  "size_bytes": %s,\n  "sha256": "%s",\n  "build_command": "blood build --lto full --opt z harness.native.main -o harness-native",\n  "blood_version": "%s"\n}\n' "$native_size" "$native_sha" "$version" > "$out/native-binary.json"
find_size=$(stat -c %s harness-find)
find_sha=$(sha256sum harness-find | cut -d' ' -f1)
printf '{\n  "path": "harness-find",\n  "size_bytes": %s,\n  "sha256": "%s",\n  "build_command": "blood build --target x86_64-unknown-linux-musl --lto full --opt z harness.find.main -o harness-find",\n  "blood_version": "%s"\n}\n' "$find_size" "$find_sha" "$version" > "$out/find-binary.json"
find_fd_size=$(stat -c %s harness-find-fd)
find_fd_sha=$(sha256sum harness-find-fd | cut -d' ' -f1)
printf '{\n  "path": "harness-find-fd",\n  "size_bytes": %s,\n  "sha256": "%s",\n  "build_command": "blood build --target x86_64-unknown-linux-musl --lto full --opt z harness.find_fd.main -o harness-find-fd",\n  "blood_version": "%s"\n}\n' "$find_fd_size" "$find_fd_sha" "$version" > "$out/find-fd-binary.json"
json_size=$(stat -c %s harness-json)
json_sha=$(sha256sum harness-json | cut -d' ' -f1)
printf '{\n  "path": "harness-json",\n  "size_bytes": %s,\n  "sha256": "%s",\n  "build_command": "blood build --target x86_64-unknown-linux-musl --lto full --opt z harness.json.main -o harness-json",\n  "blood_version": "%s"\n}\n' "$json_size" "$json_sha" "$version" > "$out/json-binary.json"
json_jq_size=$(stat -c %s harness-json-jq)
json_jq_sha=$(sha256sum harness-json-jq | cut -d' ' -f1)
printf '{\n  "path": "harness-json-jq",\n  "size_bytes": %s,\n  "sha256": "%s",\n  "build_command": "blood build --target x86_64-unknown-linux-musl --lto full --opt z harness.json_jq.main -o harness-json-jq",\n  "blood_version": "%s"\n}\n' "$json_jq_size" "$json_jq_sha" "$version" > "$out/json-jq-binary.json"
pick_size=$(stat -c %s harness-pick)
pick_sha=$(sha256sum harness-pick | cut -d' ' -f1)
printf '{\n  "path": "harness-pick",\n  "size_bytes": %s,\n  "sha256": "%s",\n  "build_command": "blood build --target x86_64-unknown-linux-musl --lto full --opt z harness.pick.main -o harness-pick",\n  "blood_version": "%s"\n}\n' "$pick_size" "$pick_sha" "$version" > "$out/pick-binary.json"
pick_fzf_size=$(stat -c %s harness-pick-fzf)
pick_fzf_sha=$(sha256sum harness-pick-fzf | cut -d' ' -f1)
printf '{\n  "path": "harness-pick-fzf",\n  "size_bytes": %s,\n  "sha256": "%s",\n  "build_command": "blood build --target x86_64-unknown-linux-musl --lto full --opt z harness.pick_fzf.main -o harness-pick-fzf",\n  "blood_version": "%s"\n}\n' "$pick_fzf_size" "$pick_fzf_sha" "$version" > "$out/pick-fzf-binary.json"
diff_size=$(stat -c %s harness-diff)
diff_sha=$(sha256sum harness-diff | cut -d' ' -f1)
printf '{\n  "path": "harness-diff",\n  "size_bytes": %s,\n  "sha256": "%s",\n  "build_command": "blood build --target x86_64-unknown-linux-musl --lto full --opt z harness.diff.main -o harness-diff",\n  "blood_version": "%s"\n}\n' "$diff_size" "$diff_sha" "$version" > "$out/diff-binary.json"
web_size=$(stat -c %s harness-web-search)
web_sha=$(sha256sum harness-web-search | cut -d' ' -f1)
printf '{\n  "path": "harness-web-search",\n  "size_bytes": %s,\n  "sha256": "%s",\n  "build_command": "blood build --target x86_64-unknown-linux-musl --lto full --opt z harness.web_search.main -o harness-web-search",\n  "blood_version": "%s"\n}\n' "$web_size" "$web_sha" "$version" > "$out/web-binary.json"
echo_size=$(stat -c %s harness-echo)
echo_sha=$(sha256sum harness-echo | cut -d' ' -f1)
printf '{\n  "path": "harness-echo",\n  "size_bytes": %s,\n  "sha256": "%s",\n  "build_command": "blood build --target x86_64-unknown-linux-musl --lto full --opt z harness.plugin_echo.main -o harness-echo",\n  "blood_version": "%s"\n}\n' "$echo_size" "$echo_sha" "$version" > "$out/echo-binary.json"
size=$(stat -c %s harness)
if [ "$size" -gt 2097152 ]; then
    printf 'core binary exceeds 2 MiB: %s bytes\n' "$size" >&2
    exit 1
fi
sha=$(sha256sum harness | cut -d' ' -f1)
printf '{\n  "path": "harness",\n  "size_bytes": %s,\n  "sha256": "%s",\n  "build_command": "blood build --target x86_64-unknown-linux-musl --lto full --opt z harness.app.main -o harness",\n  "blood_version": "%s"\n}\n' "$size" "$sha" "$version" > "$out/binary.json"
run loc env TOKEI="${TOKEI:-tokei}" python3 bench/loc.py --output "$out/loc.json" --max-code "${HARNESS_LOC_LIMIT:-175000}"
run core-reachability python3 tests/core_reachability.py ./harness --runtime ./harness-runtime --acp ./harness-acp --output "$out/core-reachability.json"
{
    for file in bootstrap.sh bench/*.sh tests/*.sh; do sh -n "$file"; done
    for file in tests/fixtures/*.c; do cc -O2 -Wall -Wextra -Werror -fsyntax-only "$file"; done
    python3 -c 'from pathlib import Path; files = list(Path("bench").glob("*.py")) + list(Path("tests").glob("*.py")) + list(Path("tests/fixtures").glob("*.py")) + list(Path("examples").glob("*.py")); [compile(p.read_bytes(), str(p), "exec") for p in files]; print(f"ok: {len(files)} Python files")'
    cc -O2 -Wall -Wextra -Werror -fsyntax-only bench/runner.c
    printf 'ok: shell, Python, and C syntax\n'
} > "$out/logs/syntax.log" 2>&1
run ask-integration tests/ask_integration.sh ./harness
run runtime-integration python3 tests/runtime_integration.py ./harness ./harness-runtime --output "$out/runtime-integration.json"
run rpc-integration python3 tests/rpc_integration.py ./harness
run harness-integration env HARNESS_EVIDENCE_DIR="$out/logs" python3 tests/harness_integration.py ./harness
run capability-tools-integration env HARNESS_EVIDENCE_DIR="$out/logs" python3 tests/capability_tools_integration.py ./harness "$out/capability-tools-integration.json"
run sandbox-integration python3 tests/sandbox_integration.py ./harness
run fleet-cli-integration python3 tests/fleet_cli_integration.py ./harness
run echo-plugin blood build --target x86_64-unknown-linux-musl --lto full --opt z harness.plugin_echo.main -o "$plugin_dir/echo"
run extension-integration env HARNESS_EVIDENCE_DIR="$out/logs" HARNES_ECHO_PLUGIN="$plugin_dir/echo" python3 tests/extension_integration.py ./harness
run extension-v2-integration python3 tests/extension_v2_integration.py ./harness ./harness-tool-echo
run extension-commands-integration python3 tests/extension_commands_integration.py ./harness ./harness-command-echo
run extension-shortcuts-integration python3 tests/extension_shortcuts_integration.py ./harness ./harness-command-echo
run extension-phase10-integration python3 tests/extension_phase10_integration.py ./harness
run extension-host-callbacks-integration python3 tests/extension_host_callbacks_integration.py ./harness
run extension-persistent-integration python3 tests/extension_persistent_integration.py ./harness ./harness-manager
run extension-v3-integration python3 tests/extension_v3_integration.py ./harness
run typescript-sdk-self-test /usr/bin/node sdk/typescript/self-test.mjs
run typescript-sdk-integration python3 tests/typescript_sdk_integration.py ./harness
run python-sdk-self-test /usr/bin/python3 sdk/python/self-test.py
run python-sdk-integration python3 tests/python_sdk_integration.py ./harness
run codemode-integration python3 tests/codemode_integration.py ./harness-codemode ./harness-tool
run codemode-pending-integration python3 tests/codemode_pending_integration.py ./harness-codemode
run agent-benchmark-smoke python3 tests/agent_benchmark_smoke.py
run curated-artifacts sh -c 'cd catalog && sha256sum -c SHA256SUMS && cmp -s ../harness-echo plugins/echo/1.0.0/bin/harness-echo && cmp -s ../harness-web-search plugins/web-search/1.0.0/bin/harness-web-search'
run installer-integration env HARNESS_EVIDENCE_DIR="$out" python3 tests/installer_integration.py ./harness
run content-integration python3 tests/content_integration.py ./harness
run content-runtime-integration python3 tests/content_runtime_integration.py ./harness
run acp-integration python3 tests/acp_integration.py ./harness ./harness-acp --output "$out/acp-integration.json"
run external-acp-client python3 tests/external_acp_client.py --project "$project" --harness ./harness --acp ./harness-acp --output "$out/external-acp-client.json"
run web-conformance python3 tests/web_search_conformance.py ./harness ./harness-manager ./harness-web-search --output "$out/web-conformance.json"
run web-modular python3 tests/web_search_modular.py ./harness ./harness-manager ./harness-web-search --output "$out/web-modular.json"
run web-benchmark python3 tests/web_search_benchmark.py ./harness ./harness-manager ./harness-web-search --iterations 30 --output "$out/web-benchmark.json"
run search-conformance-core python3 tests/search_conformance.py --harness ./harness --output "$out/search-core.json"
run search-conformance-native python3 tests/search_conformance.py --harness ./harness-native --output "$out/search-native.json"
run search-modular python3 tests/search_modular.py ./harness ./harness-native --output "$out/search-modular.json"
search_plan_dir="$plugin_dir/search-plan"
mkdir -p "$search_plan_dir/home" "$search_plan_dir/config" "$search_plan_dir/state" "$search_plan_dir/cache"
if ! search_plan=$(env -i PATH="$PATH" HOME="$search_plan_dir/home" XDG_CONFIG_HOME="$search_plan_dir/config" XDG_STATE_HOME="$search_plan_dir/state" XDG_CACHE_HOME="$search_plan_dir/cache" TMPDIR="$search_plan_dir" LANG=C.UTF-8 LC_ALL=C.UTF-8 ./harness-manager install --json --profile recommended --dry-run --yes); then
    printf 'could not derive Recommended search backend: installer dry-run failed\n' >&2
    exit 2
fi
if ! search_default=$(printf '%s\n' "$search_plan" | python3 -c '
import json, sys
plan = json.load(sys.stdin)
if plan.get("profile") != "recommended" or plan.get("ok") is not True:
    raise SystemExit("installer Recommended dry-run plan is not ok")
items = [row for row in plan.get("items", []) if row.get("capability") == "search"]
if len(items) != 1:
    raise SystemExit("installer plan must contain exactly one search selection")
row = items[0]
if row.get("status") != "ok" or row.get("backend") not in ("native", "ripgrep"):
    raise SystemExit(f"invalid Recommended search selection: {row!r}")
print(row["backend"])
'); then
    printf 'could not derive Recommended search backend from installer dry-run JSON\n' >&2
    exit 2
fi
printf 'derived Recommended search backend: %s\n' "$search_default"
run search-benchmark python3 bench/search.py "$out/search-benchmark.json" --harness ./harness --native ./harness-native --runs 90 --default-backend "$search_default"
run search-ab python3 bench/search_ab.py "$out/search-ab.json" --baseline-dir "${HARNESS_SEARCH_BASELINE_DIR:-}" --current-dir "$project" --runs 150 --budget 1.05
run find-conformance python3 tests/find_conformance.py --harness ./harness --native ./harness-find --fd ./harness-find-fd --stress --output "$out/find-conformance.json"
run find-modular python3 tests/find_modular.py ./harness ./harness-find ./harness-find-fd --native-root ./harness-native --output "$out/find-modular.json"
run find-benchmark python3 bench/find.py "$out/find-benchmark.json" --harness ./harness --native ./harness-find --fd ./harness-find-fd --runs 30
run json-conformance python3 tests/json_conformance.py --harness ./harness --native ./harness-json --jq ./harness-json-jq --output "$out/json-conformance.json"
run json-modular python3 tests/json_modular.py ./harness ./harness-json ./harness-json-jq --native-root ./harness-native --output "$out/json-modular.json"
run json-sweep python3 tests/json_sweep.py --native ./harness-json --jq ./harness-json-jq --numbers 6000 --parser-cases 600 --unicode-cases 4000 --output "$out/json-sweep.json"
run json-benchmark python3 bench/json_bench.py "$out/json-benchmark.json" --harness ./harness --native ./harness-json --jq ./harness-json-jq --runs 30
run pick-conformance python3 tests/pick_conformance.py --harness ./harness --native ./harness-pick --fzf ./harness-pick-fzf --output "$out/pick-conformance.json"
run pick-modular python3 tests/pick_modular.py ./harness ./harness-pick ./harness-pick-fzf --native-root ./harness-native --output "$out/pick-modular.json"
run pick-benchmark python3 bench/pick.py "$out/pick-benchmark.json" --harness ./harness --native ./harness-pick --fzf ./harness-pick-fzf --runs 30
run diff-conformance python3 tests/diff_conformance.py --harness ./harness --diff ./harness-diff --output "$out/diff-conformance.json"
run diff-modular python3 tests/diff_modular.py ./harness ./harness-diff --output "$out/diff-modular.json"
run diff-benchmark python3 bench/diff.py "$out/diff-benchmark.json" --harness ./harness --diff ./harness-diff --runs 30
run startup bench/run_startup.sh "$out/startup" 30
run idle-rss python3 bench/idle_rss.py --harness ./harness --reps 30 --out "$out/idle-rss.json"
run cold-cache python3 bench/cold_cache.py --harness ./harness --project "$project" --reps 30 --out "$out/cold-cache.json"
run contract-freeze python3 evidence/phase8/contract-freeze/verify-contracts-v2.py --output "$out/contract-freeze.json"
run clean-room python3 evidence/phase7/clean-room/clean-room-proof.py --project "$project" --out "$out/clean-room"
cat > "$out/logs/gate-status.json" <<EOF
{
  "check": {"command": ["blood", "check", "--all-errors"], "returncode": 0, "log": "$out/logs/check.log"},
  "lint": {"command": ["blood", "lint"], "returncode": 0, "log": "$out/logs/lint.log"},
  "test_debug": {"command": ["blood", "test", "--timeout", "20"], "returncode": 0, "log": "$out/logs/test-debug.log"},
  "test_release": {"command": ["blood", "test", "--release", "--timeout", "20", "--skip-tag", "vm"], "returncode": 0, "log": "$out/logs/test-release.log"},
  "extension_flags_tests": {"returncode": 0, "log": "$out/logs/extension-flags-tests.log"},
  "extension_events_tests": {"returncode": 0, "log": "$out/logs/extension-events-tests.log"},
  "extension_extras_ui_tests": {"returncode": 0, "log": "$out/logs/extension-extras-ui-tests.log"},
  "build": {"command": ["blood", "build", "--target", "x86_64-unknown-linux-musl", "--lto", "full", "--opt", "z", "harness.app.main", "-o", "harness"], "returncode": 0, "log": "$out/logs/build.log"},
  "release_bundle": {"returncode": 0, "log": "$out/logs/release-bundle.log", "evidence": "$out/release-bundle.json"},
  "bootstrap_integration": {"returncode": 0, "log": "$out/logs/bootstrap-integration.log", "evidence": "$out/bootstrap-integration.json"},
  "loc": {"command": ["python3", "bench/loc.py", "--output", "$out/loc.json", "--max-code", "${HARNESS_LOC_LIMIT:-175000}"], "returncode": 0, "log": "$out/logs/loc.log", "evidence": "$out/loc.json"},
  "core_reachability": {"command": ["python3", "tests/core_reachability.py", "./harness", "--runtime", "./harness-runtime", "--acp", "./harness-acp", "--output", "$out/core-reachability.json"], "returncode": 0, "log": "$out/logs/core-reachability.log", "evidence": "$out/core-reachability.json"},
  "manager_build": {"command": ["blood", "build", "--lto", "full", "--opt", "z", "harness.manager.main", "-o", "harness-manager"], "returncode": 0, "log": "$out/logs/manager-build.log", "evidence": "$out/manager-binary.json"},
  "runtime_build": {"command": ["blood", "build", "--target", "x86_64-unknown-linux-musl", "--lto", "full", "--opt", "z", "harness.runtime.main", "-o", "harness-runtime"], "returncode": 0, "log": "$out/logs/runtime-build.log", "evidence": "$out/runtime-binary.json"},
  "acp_build": {"command": ["blood", "build", "--target", "x86_64-unknown-linux-musl", "--lto", "full", "--opt", "z", "harness.acp.main", "-o", "harness-acp"], "returncode": 0, "log": "$out/logs/acp-build.log", "evidence": "$out/acp-binary.json"},
  "bimg_build": {"command": ["blood", "build", "--target", "x86_64-unknown-linux-musl", "--lto", "full", "--opt", "z", "bimgcodec.main", "-o", "harness-bimg"], "returncode": 0, "log": "$out/logs/bimg-build.log", "evidence": "$out/bimg-binary.json"},
  "rpc_build": {"command": ["blood", "build", "--target", "x86_64-unknown-linux-musl", "--lto", "full", "--opt", "z", "harness.rpcbox.main", "-o", "harness-rpc"], "returncode": 0, "log": "$out/logs/rpc-build.log"},
  "codemode_build": {"command": ["blood", "build", "--target", "x86_64-unknown-linux-musl", "--lto", "full", "--opt", "z", "harness.codemode.main", "-o", "harness-codemode"], "returncode": 0, "log": "$out/logs/codemode-build.log"},
  "tool_build": {"command": ["blood", "build", "--target", "x86_64-unknown-linux-musl", "--lto", "full", "--opt", "z", "harness.toolbox.main", "-o", "harness-tool"], "returncode": 0, "log": "$out/logs/tool-build.log"},
  "tool_echo_build": {"command": ["blood", "build", "--target", "x86_64-unknown-linux-musl", "--lto", "full", "--opt", "z", "harness.plugin_tools.main", "-o", "harness-tool-echo"], "returncode": 0, "log": "$out/logs/tool-echo-build.log"},
  "command_echo_build": {"command": ["blood", "build", "--target", "x86_64-unknown-linux-musl", "--lto", "full", "--opt", "z", "harness.plugin_commands.main", "-o", "harness-command-echo"], "returncode": 0, "log": "$out/logs/command-echo-build.log"},
  "sdk_demo_build": {"command": ["blood", "build", "--target", "x86_64-unknown-linux-musl", "--lto", "full", "--opt", "z", "harness.sdk_demo.main", "-o", "harness-sdk-demo"], "returncode": 0, "log": "$out/logs/sdk-demo-build.log"},
  "web_build": {"command": ["blood", "build", "--target", "x86_64-unknown-linux-musl", "--lto", "full", "--opt", "z", "harness.web_search.main", "-o", "harness-web-search"], "returncode": 0, "log": "$out/logs/web-build.log", "evidence": "$out/web-binary.json"},
  "echo_build": {"command": ["blood", "build", "--target", "x86_64-unknown-linux-musl", "--lto", "full", "--opt", "z", "harness.plugin_echo.main", "-o", "harness-echo"], "returncode": 0, "log": "$out/logs/echo-build.log", "evidence": "$out/echo-binary.json"},
  "native_build": {"command": ["blood", "build", "--lto", "full", "--opt", "z", "harness.native.main", "-o", "harness-native"], "returncode": 0, "log": "$out/logs/native-build.log"},
  "find_build": {"command": ["blood", "build", "--target", "x86_64-unknown-linux-musl", "--lto", "full", "--opt", "z", "harness.find.main", "-o", "harness-find"], "returncode": 0, "log": "$out/logs/find-build.log", "evidence": "$out/find-binary.json"},
  "find_fd_build": {"command": ["blood", "build", "--target", "x86_64-unknown-linux-musl", "--lto", "full", "--opt", "z", "harness.find_fd.main", "-o", "harness-find-fd"], "returncode": 0, "log": "$out/logs/find-fd-build.log", "evidence": "$out/find-fd-binary.json"},
  "json_build": {"command": ["blood", "build", "--target", "x86_64-unknown-linux-musl", "--lto", "full", "--opt", "z", "harness.json.main", "-o", "harness-json"], "returncode": 0, "log": "$out/logs/json-build.log", "evidence": "$out/json-binary.json"},
  "json_jq_build": {"command": ["blood", "build", "--target", "x86_64-unknown-linux-musl", "--lto", "full", "--opt", "z", "harness.json_jq.main", "-o", "harness-json-jq"], "returncode": 0, "log": "$out/logs/json-jq-build.log", "evidence": "$out/json-jq-binary.json"},
  "pick_build": {"command": ["blood", "build", "--target", "x86_64-unknown-linux-musl", "--lto", "full", "--opt", "z", "harness.pick.main", "-o", "harness-pick"], "returncode": 0, "log": "$out/logs/pick-build.log", "evidence": "$out/pick-binary.json"},
  "pick_fzf_build": {"command": ["blood", "build", "--target", "x86_64-unknown-linux-musl", "--lto", "full", "--opt", "z", "harness.pick_fzf.main", "-o", "harness-pick-fzf"], "returncode": 0, "log": "$out/logs/pick-fzf-build.log", "evidence": "$out/pick-fzf-binary.json"},
  "diff_build": {"command": ["blood", "build", "--target", "x86_64-unknown-linux-musl", "--lto", "full", "--opt", "z", "harness.diff.main", "-o", "harness-diff"], "returncode": 0, "log": "$out/logs/diff-build.log", "evidence": "$out/diff-binary.json"},
  "ask_integration": {"returncode": 0, "log": "$out/logs/ask-integration.log"},
  "runtime_integration": {"returncode": 0, "log": "$out/logs/runtime-integration.log", "evidence": "$out/runtime-integration.json"},
  "harness_integration": {"returncode": 0, "log": "$out/logs/harness-integration.log"},
  "capability_tools_integration": {"returncode": 0, "log": "$out/logs/capability-tools-integration.log", "evidence": "$out/capability-tools-integration.json"},
  "sandbox_integration": {"returncode": 0, "log": "$out/logs/sandbox-integration.log"},
  "fleet_cli_integration": {"returncode": 0, "log": "$out/logs/fleet-cli-integration.log"},
  "echo_plugin": {"returncode": 0, "log": "$out/logs/echo-plugin.log"},
  "extension_integration": {"returncode": 0, "log": "$out/logs/extension-integration.log"},
  "extension_v2_integration": {"returncode": 0, "log": "$out/logs/extension-v2-integration.log"},
  "extension_commands_integration": {"returncode": 0, "log": "$out/logs/extension-commands-integration.log"},
  "extension_shortcuts_integration": {"returncode": 0, "log": "$out/logs/extension-shortcuts-integration.log"},
  "extension_phase10_integration": {"returncode": 0, "log": "$out/logs/extension-phase10-integration.log"},
  "extension_host_callbacks_integration": {"returncode": 0, "log": "$out/logs/extension-host-callbacks-integration.log"},
  "extension_persistent_integration": {"returncode": 0, "log": "$out/logs/extension-persistent-integration.log"},
  "extension_v3_integration": {"returncode": 0, "log": "$out/logs/extension-v3-integration.log"},
  "typescript_sdk_self_test": {"returncode": 0, "log": "$out/logs/typescript-sdk-self-test.log"},
  "typescript_sdk_integration": {"returncode": 0, "log": "$out/logs/typescript-sdk-integration.log"},
  "python_sdk_self_test": {"returncode": 0, "log": "$out/logs/python-sdk-self-test.log"},
  "python_sdk_integration": {"returncode": 0, "log": "$out/logs/python-sdk-integration.log"},
  "codemode_integration": {"returncode": 0, "log": "$out/logs/codemode-integration.log"},
  "codemode_pending_integration": {"returncode": 0, "log": "$out/logs/codemode-pending-integration.log"},
  "agent_benchmark_smoke": {"returncode": 0, "log": "$out/logs/agent-benchmark-smoke.log"},
  "curated_artifacts": {"returncode": 0, "log": "$out/logs/curated-artifacts.log"},
  "installer_integration": {"returncode": 0, "log": "$out/logs/installer-integration.log", "evidence": "$out/installer-integration.json"},
  "content_integration": {"returncode": 0, "log": "$out/logs/content-integration.log"},
  "content_runtime_integration": {"returncode": 0, "log": "$out/logs/content-runtime-integration.log"},
  "acp_integration": {"returncode": 0, "log": "$out/logs/acp-integration.log", "evidence": "$out/acp-integration.json"},
  "rpc_integration": {"returncode": 0, "log": "$out/logs/rpc-integration.log"},
  "external_acp_client": {"returncode": 0, "log": "$out/logs/external-acp-client.log", "evidence": "$out/external-acp-client.json"},
  "web_conformance": {"returncode": 0, "log": "$out/logs/web-conformance.log", "evidence": "$out/web-conformance.json"},
  "web_modular": {"returncode": 0, "log": "$out/logs/web-modular.log", "evidence": "$out/web-modular.json"},
  "web_benchmark": {"returncode": 0, "log": "$out/logs/web-benchmark.log", "evidence": "$out/web-benchmark.json"},
  "search_conformance_core": {"returncode": 0, "log": "$out/logs/search-conformance-core.log", "evidence": "$out/search-core.json"},
  "search_conformance_native": {"returncode": 0, "log": "$out/logs/search-conformance-native.log", "evidence": "$out/search-native.json"},
  "search_modular": {"returncode": 0, "log": "$out/logs/search-modular.log", "evidence": "$out/search-modular.json"},
  "search_benchmark": {"returncode": 0, "log": "$out/logs/search-benchmark.log", "evidence": "$out/search-benchmark.json"},
  "search_ab": {"command": ["python3", "bench/search_ab.py", "$out/search-ab.json", "--baseline-dir", "${HARNESS_SEARCH_BASELINE_DIR:-}", "--current-dir", "$project", "--runs", "150", "--budget", "1.05"], "returncode": 0, "log": "$out/logs/search-ab.log", "evidence": "$out/search-ab.json"},
  "find_conformance": {"returncode": 0, "log": "$out/logs/find-conformance.log", "evidence": "$out/find-conformance.json"},
  "find_modular": {"returncode": 0, "log": "$out/logs/find-modular.log", "evidence": "$out/find-modular.json"},
  "find_benchmark": {"returncode": 0, "log": "$out/logs/find-benchmark.log", "evidence": "$out/find-benchmark.json"},
  "json_conformance": {"returncode": 0, "log": "$out/logs/json-conformance.log", "evidence": "$out/json-conformance.json"},
  "json_modular": {"returncode": 0, "log": "$out/logs/json-modular.log", "evidence": "$out/json-modular.json"},
  "json_sweep": {"returncode": 0, "log": "$out/logs/json-sweep.log", "evidence": "$out/json-sweep.json"},
  "json_benchmark": {"returncode": 0, "log": "$out/logs/json-benchmark.log", "evidence": "$out/json-benchmark.json"},
  "pick_conformance": {"returncode": 0, "log": "$out/logs/pick-conformance.log", "evidence": "$out/pick-conformance.json"},
  "pick_modular": {"returncode": 0, "log": "$out/logs/pick-modular.log", "evidence": "$out/pick-modular.json"},
  "pick_benchmark": {"returncode": 0, "log": "$out/logs/pick-benchmark.log", "evidence": "$out/pick-benchmark.json"},
  "diff_conformance": {"returncode": 0, "log": "$out/logs/diff-conformance.log", "evidence": "$out/diff-conformance.json"},
  "diff_modular": {"returncode": 0, "log": "$out/logs/diff-modular.log", "evidence": "$out/diff-modular.json"},
  "diff_benchmark": {"returncode": 0, "log": "$out/logs/diff-benchmark.log", "evidence": "$out/diff-benchmark.json"},
  "startup": {"returncode": 0, "log": "$out/logs/startup.log", "evidence": "$out/startup/gates.json"},
  "idle_rss": {"returncode": 0, "log": "$out/logs/idle-rss.log", "evidence": "$out/idle-rss.json"},
  "cold_cache": {"returncode": 0, "log": "$out/logs/cold-cache.log", "evidence": "$out/cold-cache.json"},
  "contract_freeze": {"command": ["python3", "evidence/phase8/contract-freeze/verify-contracts-v2.py", "--output", "$out/contract-freeze.json"], "returncode": 0, "log": "$out/logs/contract-freeze.log", "evidence": "$out/contract-freeze.json"},
  "clean_room": {"command": ["python3", "evidence/phase7/clean-room/clean-room-proof.py", "--project", "$project", "--out", "$out/clean-room"], "returncode": 0, "log": "$out/logs/clean-room.log", "evidence": "$out/clean-room/clean-room.json"}
}
EOF
printf 'ok: all gates passed; evidence in %s\n' "$out"
