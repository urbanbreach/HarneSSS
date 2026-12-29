#!/bin/sh
# Build a local Debian package from a SHA-256-verified HarneSSS release archive.
# This is a packaging integration template: it does not download anything and
# requires an already-verified local archive plus dpkg-deb on the build host.
# The release channel/version/archive/digest are read from release.lock, and the
# archive must match the lock digest before any staging occurs.
set -eu

usage() {
    printf 'usage: build-deb.sh ARCHIVE OUT.deb\n' >&2
    exit 2
}

[ "$#" -eq 2 ] || usage
archive=$1
out=$2
case "$archive" in
    /*) ;;
    *) archive="$PWD/$archive" ;;
esac
case "$out" in
    /*) ;;
    *) out="$PWD/$out" ;;
esac

project=$(CDPATH= cd -- "$(dirname -- "$0")/../../.." && pwd)
lock="$project/release.lock"
[ -f "$lock" ] || { printf 'build-deb: release.lock not found: %s\n' "$lock" >&2; exit 1; }
version=""
platform=""
channel=""
lock_archive=""
expected=""
while IFS='=' read -r key value; do
    case "$key" in
        version) version=$value ;;
        platform) platform=$value ;;
        channel) channel=$value ;;
        archive) lock_archive=$value ;;
        sha256) expected=$value ;;
    esac
done < "$lock"
[ -n "$version" ] && [ -n "$lock_archive" ] && [ -n "$expected" ] \
    || { printf 'build-deb: release.lock must pin version, archive, and sha256\n' >&2; exit 1; }
case "$lock_archive" in
    ""|*/*|*..*|*[!A-Za-z0-9._-]*) printf 'build-deb: invalid archive name\n' >&2; exit 1 ;;
esac
case "$expected" in
    ""|*[!0-9a-f]*) printf 'build-deb: invalid lock sha256\n' >&2; exit 1 ;;
esac
[ "${#expected}" -eq 64 ] || { printf 'build-deb: invalid lock sha256 length\n' >&2; exit 1; }
[ "$platform" = "linux-x86_64-v3" ] \
    || { printf 'build-deb: unsupported platform: %s\n' "$platform" >&2; exit 1; }
[ "${channel:-stable}" = "stable" ] \
    || { printf 'build-deb: channel is not stable: %s\n' "$channel" >&2; exit 1; }
[ "$(basename -- "$archive")" = "$lock_archive" ] \
    || { printf 'build-deb: archive name must match release.lock (%s)\n' "$lock_archive" >&2; exit 1; }
[ ! -L "$archive" ] || { printf 'build-deb: archive must not be a symlink\n' >&2; exit 1; }
[ -f "$archive" ] || { printf 'build-deb: archive not found: %s\n' "$archive" >&2; exit 1; }
[ -x /usr/bin/sha256sum ] || { printf 'build-deb: required tool missing: /usr/bin/sha256sum\n' >&2; exit 1; }
DPKG_DEB=/usr/bin/dpkg-deb
[ -x "$DPKG_DEB" ] || { printf 'build-deb: required tool missing: %s\n' "$DPKG_DEB" >&2; exit 1; }
command -v tar >/dev/null 2>&1 || { printf 'build-deb: required tool missing: tar\n' >&2; exit 1; }

tmp=$(mktemp -d "${TMPDIR:-/tmp}/harness-deb.XXXXXX")
trap 'rm -rf "$tmp"' 0 1 2 15
if ! printf '%s  %s\n' "$expected" "$lock_archive" \
    | (cd "$(dirname -- "$archive")" && /usr/bin/sha256sum -c - >/dev/null 2>&1); then
    printf 'build-deb: SHA-256 verification failed for %s\n' "$lock_archive" >&2
    exit 1
fi

root="$tmp/root"
libdir="$root/usr/lib/harness"
mkdir -p "$libdir" "$root/usr/bin" "$root/DEBIAN"
tar -xzf "$archive" -C "$libdir" --no-same-owner --no-same-permissions
[ -x "$libdir/harness" ] || { printf 'build-deb: archive harness is not executable\n' >&2; exit 1; }
[ -f "$libdir/components.json" ] || { printf 'build-deb: archive is missing components.json\n' >&2; exit 1; }
[ -f "$libdir/catalog/SHA256SUMS" ] || { printf 'build-deb: archive is missing catalog/SHA256SUMS\n' >&2; exit 1; }
(cd "$libdir/catalog" && /usr/bin/sha256sum -c SHA256SUMS >/dev/null) \
    || { printf 'build-deb: catalog checksum verification failed\n' >&2; exit 1; }
printf '#!/bin/sh\nexec /usr/lib/harness/harness "$@"\n' > "$root/usr/bin/harness"

cat > "$root/DEBIAN/control" <<EOF
Package: harness
Version: ${version}
Section: utils
Priority: optional
Architecture: amd64
Maintainer: HarneSSS contributors <maintainers@harness.invalid>
Homepage: https://github.com/urbanbreach/HarneSSS
Depends: libc6
Description: Small native coding harness
 HarneSSS release archive for Linux x86-64-v3 with pinned catalog artifacts.
EOF
find "$root/usr/lib/harness" -type f -perm /111 -exec chmod 0755 {} +
find "$root/usr" -type f ! -perm /111 -exec chmod 0644 {} +
chmod 0755 "$root/usr/bin/harness"
chmod -R g-w,o-w "$root"

mkdir -p "$(dirname -- "$out")"
SOURCE_DATE_EPOCH=0 "$DPKG_DEB" --root-owner-group --build "$root" "$out" >/dev/null
printf '%s\n' "$out"
