#!/bin/sh
set -eu

project=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
out=${1:-"${TMPDIR:-/tmp}/harnes-sidecar-integration"}
mkdir -p "$out"
cd "$project"
blood build --lto thin --opt 3 harness.plugin_echo.main -o "$out/echo"
blood build --lto thin --opt 3 harness.echo_driver.main -o "$out/driver"
blood build --lto thin --opt 3 harness.sidecar_bench.main -o "$out/bench"
"$out/driver" "$out/echo"
"$out/bench" "$out/echo" 1000
