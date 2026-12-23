#!/bin/sh
set -eu
project=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
out=${1:-"$project/evidence/phase1"}
mkdir -p "$out/logs"
rm -f "$out/logs/gate-status.json" "$out/binary.json" "$out/manager-binary.json"
cd "$project"
plugin_dir=$(mktemp -d "${TMPDIR:-/tmp}/harnes-gate-plugin.XXXXXX")
trap 'rm -rf "$plugin_dir"' EXIT HUP INT TERM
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
run test-release blood test --release --timeout 20
run build blood build --lto thin --opt 3 harness.app.main -o harness
run manager-build blood build --lto thin --opt 3 harness.manager.main -o harness-manager
version=$(blood --version)
manager_size=$(stat -c %s harness-manager)
manager_sha=$(sha256sum harness-manager | cut -d' ' -f1)
printf '{\n  "path": "harness-manager",\n  "size_bytes": %s,\n  "sha256": "%s",\n  "build_command": "blood build --lto thin --opt 3 harness.manager.main -o harness-manager",\n  "blood_version": "%s"\n}\n' "$manager_size" "$manager_sha" "$version" > "$out/manager-binary.json"
size=$(stat -c %s harness)
sha=$(sha256sum harness | cut -d' ' -f1)
printf '{\n  "path": "harness",\n  "size_bytes": %s,\n  "sha256": "%s",\n  "build_command": "blood build --lto thin --opt 3 harness.app.main -o harness",\n  "blood_version": "%s"\n}\n' "$size" "$sha" "$version" > "$out/binary.json"
{
    for file in bench/*.sh tests/*.sh; do sh -n "$file"; done
    python3 -c 'from pathlib import Path; files = list(Path("bench").glob("*.py")) + list(Path("tests").glob("*.py")); [compile(p.read_bytes(), str(p), "exec") for p in files]; print(f"ok: {len(files)} Python files")'
    cc -O2 -Wall -Wextra -Werror -fsyntax-only bench/runner.c
    printf 'ok: shell, Python, and C syntax\n'
} > "$out/logs/syntax.log" 2>&1
run ask-integration tests/ask_integration.sh ./harness
run harness-integration env HARNESS_EVIDENCE_DIR="$out/logs" python3 tests/harness_integration.py ./harness
run echo-plugin blood build --lto thin --opt 3 harness.plugin_echo.main -o "$plugin_dir/echo"
run extension-integration env HARNESS_EVIDENCE_DIR="$out/logs" HARNES_ECHO_PLUGIN="$plugin_dir/echo" python3 tests/extension_integration.py ./harness
cat > "$out/logs/gate-status.json" <<EOF
{
  "check": {"command": ["blood", "check", "--all-errors"], "returncode": 0, "log": "$out/logs/check.log"},
  "lint": {"command": ["blood", "lint"], "returncode": 0, "log": "$out/logs/lint.log"},
  "test_debug": {"command": ["blood", "test", "--timeout", "20"], "returncode": 0, "log": "$out/logs/test-debug.log"},
  "test_release": {"command": ["blood", "test", "--release", "--timeout", "20"], "returncode": 0, "log": "$out/logs/test-release.log"},
  "build": {"command": ["blood", "build", "--lto", "thin", "--opt", "3", "harness.app.main", "-o", "harness"], "returncode": 0, "log": "$out/logs/build.log"},
  "manager_build": {"command": ["blood", "build", "--lto", "thin", "--opt", "3", "harness.manager.main", "-o", "harness-manager"], "returncode": 0, "log": "$out/logs/manager-build.log"},
  "ask_integration": {"returncode": 0, "log": "$out/logs/ask-integration.log"},
  "harness_integration": {"returncode": 0, "log": "$out/logs/harness-integration.log"},
  "echo_plugin": {"returncode": 0, "log": "$out/logs/echo-plugin.log"},
  "extension_integration": {"returncode": 0, "log": "$out/logs/extension-integration.log"}
}
EOF
printf 'ok: all gates passed; evidence in %s\n' "$out"
