#!/bin/sh
# HarneSSS bootstrap: download, checksum-verify, unpack, and launch the pinned
# release installer. Defaults come from release.lock beside this script; only
# HTTPS or exact loopback HTTP URLs are accepted. Network downloads are pinned
# by SHA-256 (checksums, not signatures; see docs/security.md).
set -eu

here=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
lock="$here/release.lock"
url=""
prefix=""

usage() {
    cat <<'EOF'
usage: bootstrap.sh [--lock FILE] [--url URL] [--prefix DIR] [--] [INSTALL_ARGS...]

Download and verify the pinned HarneSSS release archive from release.lock,
install the release under DIR (default: $XDG_DATA_HOME/harness, fallback
$HOME/.local/share/harness), then run its `harness install` with INSTALL_ARGS.
--dry-run, --json, --yes, --profile, --set, --plugin, --catalog, and
--trust-project are forwarded unchanged to `harness install`.
EOF
}

die() {
    printf 'bootstrap: %s\n' "$*" >&2
    exit 1
}

while [ "$#" -gt 0 ]; do
    case "$1" in
        --help|-h)
            usage
            exit 0
            ;;
        --lock)
            [ "$#" -ge 2 ] || die "--lock requires a path"
            lock=$2
            shift 2
            ;;
        --url)
            [ "$#" -ge 2 ] || die "--url requires a URL"
            url=$2
            shift 2
            ;;
        --prefix)
            [ "$#" -ge 2 ] || die "--prefix requires a directory"
            prefix=$2
            shift 2
            ;;
        --)
            shift
            break
            ;;
        *)
            break
            ;;
    esac
done

[ -f "$lock" ] || die "release lock not found: $lock"
lock_archive=""
expected=""
lock_url=""
while IFS='=' read -r key value; do
    case "$key" in
        archive) lock_archive=$value ;;
        sha256) expected=$value ;;
        url) lock_url=$value ;;
    esac
done < "$lock"

[ -n "$lock_archive" ] || die "release.lock is missing archive="
[ -n "$expected" ] || die "release.lock is missing sha256="
case "$lock_archive" in
    ""|*/*|*..*|*[!A-Za-z0-9._-]*) die "invalid archive name in release lock" ;;
esac
case "$expected" in
    *[!0-9a-f]*) die "release.lock sha256 must be lowercase hex" ;;
esac
[ "${#expected}" -eq 64 ] || die "release.lock sha256 must be 64 hex digits"

[ -n "$url" ] || url=$lock_url
[ -n "$url" ] || die "release lock has no url and --url was not provided"
case "$url" in
    https://*) ;;
    http://*)
        loopback_url=$url
        case "$loopback_url" in
            http://127.0.0.1:*) rest=${loopback_url#http://127.0.0.1:} ;;
            http://localhost:*) rest=${loopback_url#http://localhost:} ;;
            http://\[::1\]:*) rest=${loopback_url#http://\[::1\]:} ;;
            *) die "refusing non-HTTPS/non-loopback URL: $url" ;;
        esac
        case "$rest" in
            */*) port=${rest%%/*} ;;
            *) port=$rest ;;
        esac
        case "$port" in
            ""|*[!0-9]*|*@*) die "refusing loopback URL with invalid authority: $url" ;;
        esac
        [ "${#port}" -le 5 ] || die "refusing loopback URL with invalid port: $url"
        ;;
    *) die "refusing non-HTTPS/non-loopback URL: $url" ;;
esac

if [ -z "$prefix" ]; then
    [ -n "${HOME:-}" ] && [ "${HOME#/}" != "$HOME" ] || die "HOME must be absolute or pass --prefix"
    if [ -n "${XDG_DATA_HOME:-}" ]; then
        [ "${XDG_DATA_HOME#/}" != "$XDG_DATA_HOME" ] || die "XDG_DATA_HOME must be absolute"
        prefix="$XDG_DATA_HOME/harness"
    else
        prefix="$HOME/.local/share/harness"
    fi
fi
case "$prefix" in
    /*) ;;
    *) die "--prefix must be absolute" ;;
esac
while [ "$prefix" != "/" ] && [ "${prefix%/}" != "$prefix" ]; do
    prefix=${prefix%/}
done
[ "$prefix" != "/" ] || die "refusing to install over /"
[ ! -L "$prefix" ] || die "install prefix must not be a symlink"
if [ -e "$prefix" ] && [ ! -d "$prefix" ]; then
    die "install prefix exists and is not a directory"
fi

CURL=/usr/bin/curl
SHA256SUM=/usr/bin/sha256sum
TAR=/usr/bin/tar
for tool in "$CURL" "$SHA256SUM" "$TAR"; do
    [ -x "$tool" ] || die "required tool missing: $tool"
done

tmp=$(mktemp -d "${TMPDIR:-/tmp}/harness-bootstrap.XXXXXX") || die "mktemp failed"
stage=""
backup=""
installing=0
cleanup() {
    rc=$?
    trap - 0 1 2 15
    [ -n "$tmp" ] && rm -rf "$tmp"
    [ -n "$stage" ] && rm -rf "$stage"
    if [ -n "$backup" ] && [ -e "$backup" ]; then
        if [ "$installing" = 1 ] || [ ! -e "$prefix" ]; then
            rm -rf "$prefix" 2>/dev/null || true
            mv "$backup" "$prefix" 2>/dev/null || true
        else
            rm -rf "$backup" 2>/dev/null || true
        fi
    fi
    exit "$rc"
}
trap cleanup 0 1 2 15

archive_path="$tmp/$lock_archive"
if ! "$CURL" -fsSL --max-time 120 --proto '=https,http' --proto-redir '=https' "$url" -o "$archive_path"; then
    die "download failed: $url"
fi
if ! printf '%s  %s\n' "$expected" "$lock_archive" | (cd "$tmp" && "$SHA256SUM" -c - >/dev/null 2>&1); then
    die "SHA-256 verification failed for $lock_archive"
fi

if ! "$TAR" -tzf "$archive_path" > "$tmp/members"; then
    die "release archive is not a valid gzip tar"
fi
while IFS= read -r member; do
    [ -n "$member" ] || die "release archive contains an empty member name"
    case "$member" in
        /*) die "release archive contains an absolute path: $member" ;;
    esac
    case "/$member/" in
        */../*) die "release archive contains parent traversal: $member" ;;
    esac
done < "$tmp/members"
if ! "$TAR" -tvzf "$archive_path" | awk 'BEGIN { bad = 0 } { t = substr($0, 1, 1); if (t != "-" && t != "d") bad = 1 } END { exit bad }'; then
    die "release archive contains symlinks, hardlinks, or special files"
fi

parent=$(dirname -- "$prefix")
mkdir -p "$parent"
stage="${prefix}.stage.$$"
[ ! -e "$stage" ] || die "staging directory already exists: $stage"
mkdir "$stage"
if ! "$TAR" -xzf "$archive_path" -C "$stage" --no-same-owner --no-same-permissions; then
    die "release archive extraction failed"
fi
for required in harness harness-runtime harness-manager harness-acp harness-native \
    harness-find harness-find-fd harness-json harness-json-jq harness-pick \
    harness-pick-fzf harness-diff harness-web-search harness-echo catalog/SHA256SUMS LICENSE; do
    [ -f "$stage/$required" ] || die "release archive is missing $required"
done
[ -x "$stage/harness" ] || die "release harness is not executable"
(cd "$stage/catalog" && "$SHA256SUM" -c SHA256SUMS >/dev/null) || die "catalog checksum verification failed"

if [ -e "$prefix" ]; then
    backup="${prefix}.backup.$$"
    [ ! -e "$backup" ] || die "backup directory already exists: $backup"
    mv "$prefix" "$backup"
fi
installing=1
mv "$stage" "$prefix"
stage=""

set +e
"$prefix/harness" install "$@"
rc=$?
set -e
if [ "$rc" -ne 0 ]; then
    rm -rf "$prefix"
    if [ -n "$backup" ] && [ -e "$backup" ]; then
        mv "$backup" "$prefix"
        backup=""
    fi
    installing=0
    exit "$rc"
fi
installing=0
if [ -n "$backup" ]; then
    rm -rf "$backup"
    backup=""
fi
exit 0
