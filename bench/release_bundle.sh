#!/bin/sh
# Build a deterministic release archive containing the built binaries, the
# curated catalog, LICENSE, and the release component manifest (components.json).
# Run after bench/gates.sh builds the entries. Archive metadata (order, mtime,
# owner, modes) and gzip headers are fixed, so identical inputs produce
# byte-identical output and match the SHA-256 pinned in release.lock.
set -eu

project=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
out=${1:?usage: release_bundle.sh OUT.tar.gz}
case "$out" in
    /*) ;;
    *) out="$project/$out" ;;
esac
mkdir -p "$(dirname -- "$out")"

cd "$project"

lock="$project/release.lock"
version=""
platform=""
channel=""
if [ -f "$lock" ]; then
    while IFS='=' read -r key value; do
        case "$key" in
            version) version=$value ;;
            platform) platform=$value ;;
            channel) channel=$value ;;
        esac
    done < "$lock"
fi
[ -n "$version" ] || { printf 'release_bundle: release.lock is missing version=\n' >&2; exit 1; }
[ -n "$platform" ] || { printf 'release_bundle: release.lock is missing platform=\n' >&2; exit 1; }
[ -n "$channel" ] || channel=stable
for value in "$version" "$platform" "$channel"; do
    case "$value" in
        ""|*[!A-Za-z0-9._+-]*) printf 'release_bundle: invalid release metadata: %s\n' "$value" >&2; exit 1 ;;
    esac
done

tmp=$(mktemp -d "${TMPDIR:-/tmp}/harness-release-bundle.XXXXXX")
trap 'rm -rf "$tmp"' 0 1 2 15

core_list="$tmp/core.list"
helpers_list="$tmp/helpers.list"
optional_list="$tmp/optional.list"
catalog_list="$tmp/catalog.list"
license_list="$tmp/license.list"
members="$tmp/members"
manifest_dir="$tmp/manifest"
manifest="$manifest_dir/components.json"
mkdir -p "$manifest_dir"

printf '%s\n' \
    harness harness-runtime harness-manager harness-acp harness-native > "$core_list"
printf '%s\n' \
    harness-find harness-find-fd harness-json harness-json-jq harness-pick \
    harness-pick-fzf harness-diff harness-web-search harness-echo harness-bimg > "$helpers_list"
printf '%s\n' \
    harness-rpc harness-tool harness-codemode harness-tool-echo harness-sdk-demo > "$optional_list"
printf '%s\n' LICENSE > "$license_list"
find catalog -type f -print | LC_ALL=C sort > "$catalog_list"

while IFS= read -r required; do
    [ -f "$required" ] || { printf 'release bundle missing required file: %s\n' "$required" >&2; exit 1; }
done < "$core_list"
while IFS= read -r required; do
    [ -f "$required" ] || { printf 'release bundle missing required file: %s\n' "$required" >&2; exit 1; }
done < "$helpers_list"
while IFS= read -r required; do
    [ -f "$required" ] || { printf 'release bundle missing required file: %s\n' "$required" >&2; exit 1; }
done < "$optional_list"
[ -f LICENSE ] || { printf 'release bundle missing required file: LICENSE\n' >&2; exit 1; }
[ -s "$catalog_list" ] || { printf 'release bundle missing catalog files\n' >&2; exit 1; }
while IFS= read -r required; do
    [ -f "$required" ] || { printf 'release bundle missing required file: %s\n' "$required" >&2; exit 1; }
done < "$catalog_list"

cat "$core_list" "$helpers_list" "$optional_list" "$license_list" "$catalog_list" > "$members"
LC_ALL=C sort -o "$members" "$members"

printf '{\n  "format_version": 1,\n  "version": "%s",\n  "channel": "%s",\n  "platform": "%s",\n  "components": [\n' \
    "$version" "$channel" "$platform" > "$manifest"
component_count=0

append_component() {
    cid=$1
    kind=$2
    required=$3
    listfile=$4
    [ "$component_count" -eq 0 ] || printf ',\n' >> "$manifest"
    component_count=$((component_count + 1))
    {
        printf '    {\n      "id": "%s",\n      "kind": "%s",\n      "required": %s,\n      "files": [\n' \
            "$cid" "$kind" "$required"
        file_count=0
        while IFS= read -r path; do
            [ -n "$path" ] || continue
            case "$path" in
                *[!A-Za-z0-9._/-]*) printf 'release_bundle: unsafe archive path: %s\n' "$path" >&2; exit 1 ;;
            esac
            [ "$file_count" -eq 0 ] || printf ',\n'
            file_count=$((file_count + 1))
            sum=$(sha256sum "$path" | cut -d' ' -f1)
            bytes=$(wc -c < "$path" | tr -d ' ')
            printf '        {"path": "%s", "sha256": "%s", "bytes": %s}' "$path" "$sum" "$bytes"
        done < "$listfile"
        printf '\n      ]\n    }'
    } >> "$manifest"
}

append_component core core true "$core_list"
append_component helpers helpers true "$helpers_list"
for optional in rpc tool codemode tool-echo sdk-demo; do
    printf 'harness-%s\n' "$optional" > "$tmp/optional-$optional.list"
    append_component "$optional" optional-component false "$tmp/optional-$optional.list"
done
append_component catalog catalog true "$catalog_list"
append_component license license true "$license_list"
printf '\n  ]\n}\n' >> "$manifest"

# The member list is explicitly LC_ALL=C sorted; GNU tar --sort=name only
# sorts directory recursion, so the sorted -T list is the ordering contract.
tar --format=gnu --mtime='@0' --owner=0 --group=0 --numeric-owner \
    -cf - -C "$project" -T "$members" -C "$manifest_dir" components.json \
    | gzip -n -9 > "$out"
printf '%s\n' "$out"
