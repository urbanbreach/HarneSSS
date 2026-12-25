#!/bin/sh
# Build a deterministic release archive containing the built binaries, the
# curated catalog, and LICENSE. Run after bench/gates.sh builds the entries.
set -eu

project=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
out=${1:?usage: release_bundle.sh OUT.tar.gz}
case "$out" in
    /*) ;;
    *) out="$project/$out" ;;
esac
mkdir -p "$(dirname -- "$out")"

tmp=$(mktemp -d "${TMPDIR:-/tmp}/harness-release-bundle.XXXXXX")
trap 'rm -rf "$tmp"' 0 1 2 15
list="$tmp/members"
cd "$project"

for required in harness harness-runtime harness-manager harness-acp harness-native \
    harness-find harness-find-fd harness-json harness-json-jq harness-pick \
    harness-pick-fzf harness-diff harness-web-search harness-echo catalog/SHA256SUMS LICENSE; do
    [ -f "$required" ] || { printf 'release bundle missing required file: %s\n' "$required" >&2; exit 1; }
done
{
    printf '%s\n' harness harness-runtime harness-manager harness-acp harness-native \
        harness-find harness-find-fd harness-json harness-json-jq harness-pick \
        harness-pick-fzf harness-diff harness-web-search harness-echo LICENSE
    find catalog -type f -print | LC_ALL=C sort
} > "$list"

tar --format=gnu --sort=name --mtime='@0' --owner=0 --group=0 --numeric-owner \
    -cf - -T "$list" | gzip -n -9 > "$out"
printf '%s\n' "$out"
