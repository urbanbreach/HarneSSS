#!/bin/sh
# Fetch and build a pinned musl sysroot for static Linux release binaries.
# Blood static builds remove the dynamic-loader page/binding cost measured by
# bench/compare_agents.py while staying under the launcher/runtime size caps.
set -eu

version=1.2.6
sha256=d585fd3b613c66151fc3249e8ed44f77020cb5e6c1e635a616d3f9f82460512a
project=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
cache=${XDG_CACHE_HOME:-"$HOME/.cache"}
root=${1:-"${HARNESS_MUSL_SYSROOT:-"$cache/harness-musl-sysroot"}"}

arch=$(uname -m)
case "$arch" in
    x86_64 | amd64) arch=x86_64 ;;
    aarch64 | arm64) arch=aarch64 ;;
    *)
        echo "unsupported musl host architecture: $arch" >&2
        exit 1
        ;;
esac

multiarch="$root/usr/lib/$arch-linux-musl"
arch_include="$root/usr/include/$arch-linux-musl"
marker="$root/.musl-version"
if [ -f "$marker" ] && [ "$(cat "$marker")" = "$version" ] \
    && [ -f "$multiarch/crt1.o" ] && [ -f "$multiarch/libc.a" ] && [ -f "$multiarch/libm.a" ] \
    && [ -f "$root/usr/include/stdio.h" ]; then
    if [ ! -e "$arch_include/stdlib.h" ]; then
        mkdir -p "$root/usr/include"
        rm -f "$arch_include"
        ln -s . "$arch_include"
    fi
    printf '%s\n' "$root"
    exit 0
fi

work=$(mktemp -d "${TMPDIR:-/tmp}/harness-musl.XXXXXX")
cleanup() {
    rm -rf "$work"
    return "$1"
}
trap 'cleanup $?' EXIT

archive="$work/musl-$version.tar.gz"
url="https://musl.libc.org/releases/musl-$version.tar.gz"
if command -v curl >/dev/null 2>&1; then
    curl -fsSL "$url" -o "$archive"
elif command -v wget >/dev/null 2>&1; then
    wget -qO "$archive" "$url"
else
    echo "curl or wget is required to fetch musl" >&2
    exit 1
fi
if command -v sha256sum >/dev/null 2>&1; then
    actual=$(sha256sum "$archive" | cut -d' ' -f1)
else
    actual=$(shasum -a 256 "$archive" | cut -d' ' -f1)
fi
if [ "$actual" != "$sha256" ]; then
    echo "musl source sha256 mismatch: got $actual expected $sha256" >&2
    exit 1
fi

mkdir -p "$work/src" "$work/install"
tar -xzf "$archive" -C "$work/src" --strip-components=1
(
    cd "$work/src"
    ./configure --prefix="$work/install/usr" --disable-shared >/dev/null
    make -j"${BLOOD_JOBS:-$(nproc 2>/dev/null || echo 2)}" >/dev/null
    make install >/dev/null
)

mkdir -p "$multiarch" "$root/usr/include"
cp "$work/install/usr/lib/"*.a "$work/install/usr/lib/"*.o "$multiarch/"
cp -R "$work/install/usr/include/." "$root/usr/include/"
rm -f "$root/usr/include/$arch-linux-musl"
ln -s . "$root/usr/include/$arch-linux-musl"
if [ ! -f "$multiarch/libc.a" ] || [ ! -f "$multiarch/crt1.o" ]; then
    echo "musl sysroot build did not produce libc.a/crt1.o" >&2
    exit 1
fi
printf '%s\n' "$version" > "$marker"
printf '%s\n' "$root"
