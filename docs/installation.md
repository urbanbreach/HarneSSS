# Installation

HarneSSS targets **Linux x86-64-v3** only. Linux arm64, macOS arm64, Windows x64, and Termux/Android capability probes and CI lane metadata are declared but external-runner builds, installs, and packaging are not yet verified; see [platforms.md](platforms.md). Release and helper binaries are statically linked with musl; `harness-manager` and `harness-native` are intentional glibc-dynamic exceptions (see below).

## Prerequisites

- **Blood `0.0.28`** and its matching precompiled std-store (the `blood` binary and `std-store/` directory must stay together). `workspace.blood` pins `toolchain: "0.0.28"`; `toolchain.lock` records the pinned `linux-x86_64` release archive digest verified by CI; `package.lock` pins all 11 source dependencies.
- **Clang 16+** (`$BLOOD_CC` may point to a specific compiler) and the system C toolchain/libc required by Blood.
- **Pinned musl sysroot** for static release builds: `sh scripts/fetch_musl_sysroot.sh` downloads the pinned musl `1.2.6` source (SHA-256 `d585fd3b613c66151fc3249e8ed44f77020cb5e6c1e635a616d3f9f82460512a`), verifies it, builds a `--disable-shared` sysroot under `${XDG_CACHE_HOME:-$HOME/.cache}/harness-musl-sysroot` (or `$HARNESS_MUSL_SYSROOT`/an explicit path argument), and prints the root. Static builds require `BLOOD_MUSL_SYSROOT=<that path>` plus `make`, `cc`/`gcc`, `tar`, and `curl` or `wget`.
- **Python 3** (integration tests, benchmark/evidence tooling).
- Host tools for classic/conformance paths: `rg` (ripgrep ≥ 14), `fd` (≥ 10.5.2), GNU `/usr/bin/stat` (≥ 9.12 for `find` with `fd`), `jq`, `fzf`, `git`, `curl` (≥ 8), and `tokei` for LOC reports. The native core alone does not require `rg`, `fd`, `stat`, `jq`, `fzf`, or `git`.
- Linux `x86-64-v3` CPU (AVX2/BMI2 etc.), as required by the Blood compiler/runtime.

For CI and reproducible installs, use the pinned Blood release archive and verify `SHA256SUMS.txt` (the workflow in [ci.md](ci.md) does this). `package.lock` pins all 11 Blood source dependencies by URL, commit `c3b7430d145ebedb7248e0b92a86780d14c8c211` (tag `v0.0.28`, `refs/tags/v0.0.28`), and `blake3:` hash; run `blood pkg why NAME` to inspect them.

## Build the release binaries

From the repository root:

```sh
musl_root=$(sh scripts/fetch_musl_sysroot.sh)
export BLOOD_MUSL_SYSROOT="$musl_root"
blood check
blood test --timeout 20
blood build --target x86_64-unknown-linux-musl --lto full --opt z harness.app.main -o harness
blood build --target x86_64-unknown-linux-musl --lto full --opt z harness.runtime.main -o harness-runtime
blood build --target x86_64-unknown-linux-musl --lto full --opt z harness.acp.main -o harness-acp
blood build --target x86_64-unknown-linux-musl --lto full --opt z harness.native.main -o harness-native
# Manager is intentionally glibc dynamic (no --target musl) so the test-only
# extension_integration LD_PRELOAD swap interposer can verify snapshot install.
blood build --lto full --opt z harness.manager.main -o harness-manager
```

Entry points and sizes:

| Binary | Entry | Role | Gate |
|---|---|---|---|
| `harness` | `harness.app.main` | Thin launcher/routes/status; hops to manager/runtime/ACP | ≤ 2,883,584 bytes |
| `harness-runtime` | `harness.runtime.main` | TUI, headless `ask`/`resume` | ≤ 6,815,744 bytes |
| `harness-manager` | `harness.manager.main` | Installer, doctor, catalog, extensions, content, web-search | uncapped |
| `harness-acp` | `harness.acp.main` | ACP v1 stdio server | ≤ 3,670,016 bytes |
| `harness-bimg` | `bimgcodec.main` | Bounded image codec/resize helper (uncapped) | helper |
| `harness-native` | `harness.native.main` | Native search/delegation helper | uncapped |

Helper binaries used by backend/plugin conformance and installed catalog plugins are built from their own entries: `harness.find.main` → `harness-find`, `harness.find_fd.main` → `harness-find-fd`, `harness.json.main` → `harness-json`, `harness.json_jq.main` → `harness-json-jq`, `harness.pick.main` → `harness-pick`, `harness.pick_fzf.main` → `harness-pick-fzf`, `harness.diff.main` → `harness-diff`, `harness.web_search.main` → `harness-web-search`, `harness.plugin_echo.main` → `harness-echo` (plus the optional rpc/tool/codemode/command-echo/sdk-demo entries). `bench/gates.sh` first ensures the pinned musl sysroot via `scripts/fetch_musl_sysroot.sh` (exporting `BLOOD_MUSL_SYSROOT`), then builds all of them with `--target x86_64-unknown-linux-musl --lto full --opt z` (statically linked) except `harness-manager` and `harness-native`, which are built with `--lto full --opt z` glibc dynamic, and runs the curated catalog checksum/binary comparisons. Final measured release binaries: `harness` 2,815,336 B (sha256 `e1eb51fe…`), `harness-runtime` 6,620,904 B (`09590a40…`), `harness-acp` 3,540,968 B (`2220c0b3…`), `harness-manager` 4,561,080 B (`a648ce98…`, glibc dynamic), `harness-native` 3,451,272 B (`2ad6f310…`, glibc dynamic, uncapped), `harness-bimg` 795,264 B, `harness-echo` 174,240 B (`a0e7caba…`), `harness-web-search` 456,944 B (`089e4e57…`). Catalog plugins were rebuilt static musl and updated with matching manifests/`SHA256SUMS`; the gate's `sha256sum -c` and `cmp` checks pass. `file harness` reports `statically linked`; `file harness-manager` and `file harness-native` report the glibc dynamic interpreter by design.

Keep the binaries as siblings in one directory (for example the repository root or an install directory); the launcher resolves fixed sibling names rather than `PATH` names. For a clean user install, put the sibling binaries on a private path and invoke `harness` by absolute path or put that directory first in `PATH`.

All release/helper binaries (`harness`, `harness-runtime`, `harness-acp`, `harness-bimg`, and the find/json/pick/diff/web-search/plugin helpers) are static musl builds (`blood build --target x86_64-unknown-linux-musl --lto full --opt z`). `harness-manager` and `harness-native` are the intentional exceptions: they stay glibc dynamic (`blood build --lto full --opt z`) because `tests/extension_integration.py` uses an `LD_PRELOAD` swap interposer to verify snapshot installation/rollback, which requires the dynamic loader, and the static-musl native search build regressed the search A/B gate beyond its 1.05 budget. `file harness-manager` and `file harness-native` showing `/lib64/ld-linux-x86-64.so.2` is expected; the other binaries report `statically linked`.

## Release bootstrap

`release.lock` pins the deterministic release archive (`harness-0.1.0-linux-x86_64-v3.tar.gz`,
built by `bench/release_bundle.sh` from the core binaries, official optional components,
helper binaries, `catalog/`, `LICENSE`, and the generated `components.json` manifest) by
SHA-256, version, platform, channel, and HTTPS release URL. The member list is explicitly
sorted with `LC_ALL=C`; tar metadata (mtime `0`, owner/group `0`, numeric owner) and gzip
headers (no mtime or embedded filename) are fixed, so identical inputs produce
byte-identical archives. The current re-cut release pin is SHA-256
`ff32d7369dec1d7acdea72e642f55cd9830f373d4eb6e0a2f138fd83fd41e723`
(19,744,485 bytes; `release.lock` file SHA-256
`a3530c608bc51402306555ce948f49d5e76b545d08a5eadc0718fcf3d080f03c`;
Homebrew formula and AUR `PKGBUILD` pinned to the same archive digest).
`tests/release_reproducibility.py` rebuilds twice, compares the bytes and
`release.lock` digest, validates the manifest and archive layout, and statically
reviews the installer/packaging/workflow files (310 checks pass);
`tests/bootstrap_integration.py` passes 74 checks and the curated catalog
checksum/binary comparisons pass.

`bootstrap.sh` is the POSIX shell bootstrap. It downloads that pinned archive only from
HTTPS or strict exact loopback HTTP with a numeric port and no userinfo, verifies it with
fixed `/usr/bin/sha256sum` (environment overrides are not honored), rejects
absolute/parent-traversal/symlink/hardlink/special archive members, requires the release
manifest and catalog checksums, stages and replaces the release under the prefix with
rollback on installer failure or interruption (two renames; not atomic directory exchange),
and launches that release's `harness install` with forwarded arguments. It validates the
lock's `version`, `platform` (`linux-x86_64-v3`), and `channel` (`stable`) and refuses
unsupported hosts; the only published platform is Linux x86-64-v3. The default prefix is
`$XDG_DATA_HOME/harness`, falling back to `$HOME/.local/share/harness`; a failed installer
restores any previous prefix, and an interrupted fresh install removes the partial prefix.

```sh
# Download/verify the pinned release, install it under the default prefix, and configure.
./bootstrap.sh --profile recommended

# Unattended dry-run/apply and custom plugin selection.
./bootstrap.sh --dry-run --json --profile recommended
./bootstrap.sh --yes --json --profile custom --plugin echo@1.0.0 --set search=native
```

For local verification without the public URL, pass `--url` pointing at an exact loopback
HTTP server serving the same pinned archive; checksum verification is still enforced from
`release.lock`. Checksums are not signatures: see [security.md](security.md).

### Offline and local-source installs

The bootstrap supports a local pinned archive without network access:

```sh
# Explicit local archive; still verified against release.lock's SHA-256.
./bootstrap.sh --archive ./harness-0.1.0-linux-x86_64-v3.tar.gz --profile recommended

# Offline mode resolves the archive beside the lock file (no URL fetch).
./bootstrap.sh --offline --lock ./release.lock --profile recommended
```

`--archive FILE` copies a regular non-symlink file into a private temporary directory
before verification; `--offline` resolves `<lock-dir>/<archive>` from `release.lock` and
fails if it is absent. Both modes still enforce the lock SHA-256, member safety, release
manifest metadata, and catalog SHA-256, and neither invokes the downloader. `--url` cannot
be combined with `--archive` or `--offline`. A lock without `url=` is accepted only when a
local archive source is supplied. For catalog/plugin selection, `harness install --catalog
PATH` accepts only a local verified catalog file and continues to deny network catalog
and artifact URLs; the offline bootstrap forwards installer arguments unchanged.

### PowerShell bootstrap

`install.ps1` (PowerShell 7+) mirrors `bootstrap.sh`: `-Lock`, `-Url`, `-Archive`,
`-Offline`, `-Prefix`, and installer arguments after `--`. It reads the same
`release.lock`, enforces the stable channel/platform and HTTPS-or-exact-loopback URL
policy, uses `Invoke-WebRequest` with `-MaximumRedirection 0 -NoProxy`, verifies SHA-256
with `Get-FileHash`, rejects traversal/absolute/symlink/hardlink/special members, validates
`components.json` checksums and sizes, verifies catalog `SHA256SUMS`, and stages with
backup/rollback on failure. It fails closed on non-Linux or non-x64 hosts because only
`linux-x86_64-v3` archives are published.

```powershell
pwsh ./install.ps1 -- --dry-run --json --profile recommended
pwsh ./install.ps1 -Offline -Archive ./harness-0.1.0-linux-x86_64-v3.tar.gz -- --yes --profile recommended
```

PowerShell runtime verification is recorded in `evidence/phase16/installers.md`; when
`pwsh` is unavailable on the verification host, the script is syntax-reviewed and covered
by static checks in `tests/release_reproducibility.py` only (not claimed as runtime-tested).

### Self-update and rollback

`harness update --self` (or `update --self --json`) replaces an installed prefix
only from a verified local pinned release archive. The manager reads
`release.lock` (or `HARNESS_RELEASE_LOCK`), requires `channel=stable` and a
platform matching the running host, resolves an archive from `--archive PATH`,
`HARNESS_RELEASE_ARCHIVE`, or `<lock-dir>/<archive>`, and never fetches a URL
itself. The installer/bootstrap path remains the bounded download route.

Before any swap the transaction validates:

- the archive is a regular non-symlink, non-group/other-writable file whose
  SHA-256 matches `release.lock`;
- every tar member is a relative regular file or directory with no parent
  traversal, symlink, hardlink, or special file;
- the staged `components.json` version/channel/platform matches the lock, lists
  every required release file, and every listed file's size and SHA-256 match;
- `catalog/SHA256SUMS` verifies against the staged catalog with fixed
  `/usr/bin/sha256sum` and `/usr/bin/tar` under a scrubbed environment.

The swap uses the installer stage/backup rename protocol under a shared
installer lock (`$XDG_CONFIG_HOME/harness/install.lock`, overridable
with `HARNESS_INSTALL_LOCK`; `harness install` holds the same lock while
applying). A failed rename restores the previous prefix. Stale
stage/backup directories left by an interrupted attempt are cleaned on the next
locked update; a backup left with the prefix missing is restored by the
transaction recovery helper when that prefix is targeted again (the transaction
tests cover this path, but an installed prefix that lost all binaries must be
started from a surviving copy or reinstalled). `harness install` holds the same
installer lock while applying so it cannot write installer config concurrently
with a swap. User package state, user config, and the installer config outside
the prefix are never modified. JSON/text output
reports changed components (`added`, `updated`, `removed`) with file counts.

```sh
harness update --self --archive ./harness-0.2.0-linux-x86_64-v3.tar.gz --json
harness update --check --json   # availability only; no replacement
```

Offline mode fails closed when the lock-adjacent archive is missing, the
archive checksum or staged manifest hash mismatches, or the metadata channel/
platform is unsupported. The manager does not download from `release.lock`'s
URL; use `bootstrap.sh` when network acquisition is intended.

### Release channels and versions

- `stable` is the only published channel. `release.lock` pins `version=0.1.0`,
  `platform=linux-x86_64-v3`, `channel=stable`, the archive name, its SHA-256, and the
  release download URL. Bootstraps reject any other channel value rather than guessing.
- Version tags are `v<version>` (for example `v0.1.0`); the published-release workflow
  refuses to publish when the tag does not match `release.lock`'s version.
- Beta/nightly channels, Windows/macOS/Linux-arm64/Termux archives, and signed artifacts
  are not published. Checksums are not signatures; see [security.md](security.md).
- Development builds use the repository build steps below; they are not claimed as
  published releases.

### Component manifest

The release archive includes `components.json` at its root:

```json
{
  "format_version": 1,
  "version": "0.1.0",
  "channel": "stable",
  "platform": "linux-x86_64-v3",
  "components": [
    {"id": "core", "kind": "core", "required": true, "files": [{"path": "harness", "sha256": "...", "bytes": 0}]},
    {"id": "rpc", "kind": "optional-component", "required": false, "files": [{"path": "harness-rpc", "sha256": "...", "bytes": 0}]}
  ]
}
```

`core` (`harness`, `harness-runtime`, `harness-manager`, `harness-acp`,
`harness-native`), `helpers` (find/json/pick/diff/web-search/echo helpers), `catalog`, and
`license` are required; `rpc`, `tool`, `codemode`, `tool-echo`, and `sdk-demo` are
official optional components (`"required": false`, `"kind": "optional-component"`) that
the installer selects through profiles/plugins rather than auto-enabling. The manifest
records every archived file's path, SHA-256, and byte size; bootstraps require it and check
its version/channel/platform metadata against the lock (the PowerShell script also
verifies every manifest checksum and size after extraction and before swapping the prefix).

### Package manager integrations

Local packaging integration templates live under `scripts/packaging/` and pin the same
version, URL, and SHA-256 as `release.lock`:

- `homebrew/harness.rb` — Linux x86-64 Homebrew formula; installs the release tree under
  `libexec` with a `harness` exec wrapper.
- `aur/PKGBUILD` — Arch x86-64 package that extracts the pinned archive to
  `/usr/lib/harness` with a `/usr/bin/harness` wrapper.
- `debian/build-deb.sh ARCHIVE OUT.deb` — builds a local `.deb` with `dpkg-deb` and
  `SOURCE_DATE_EPOCH=0`; it requires the already-downloaded archive, verifies the lock
  SHA-256 and catalog checksums first, and fails if `dpkg-deb` is absent.

These are repository templates, not submissions to public package registries; no registry
publication is claimed. `tests/release_reproducibility.py` checks that all templates stay
pinned to `release.lock` and that the Debian script performs no downloads.

## Clean-HOME installation

Verify a fresh configuration without touching your real XDG state:

```sh
clean=$(mktemp -d)
mkdir -p "$clean/home" "$clean/config" "$clean/state" "$clean/tmp"
env -i PATH="$PWD:/usr/local/bin:/usr/bin:/bin" \
  HOME="$clean/home" XDG_CONFIG_HOME="$clean/config" \
  XDG_STATE_HOME="$clean/state" TMPDIR="$clean/tmp" LANG=C.UTF-8 \
  ./harness install --dry-run --json --profile recommended
env -i PATH="$PWD:/usr/local/bin:/usr/bin:/bin" \
  HOME="$clean/home" XDG_CONFIG_HOME="$clean/config" \
  XDG_STATE_HOME="$clean/state" TMPDIR="$clean/tmp" LANG=C.UTF-8 \
  ./harness install --yes --json --profile recommended
env -i PATH="$PWD:/usr/local/bin:/usr/bin:/bin" \
  HOME="$clean/home" XDG_CONFIG_HOME="$clean/config" \
  XDG_STATE_HOME="$clean/state" TMPDIR="$clean/tmp" LANG=C.UTF-8 \
  ./harness doctor --json
```

`harness` requires an absolute `HOME` or `XDG_CONFIG_HOME` (and `HOME`/`XDG_STATE_HOME` for sessions). The installer writes its private config under `$XDG_CONFIG_HOME/harness/installer/config.json`; `doctor` and `status --json` are then available. See [profiles.md](profiles.md) and [troubleshooting.md](troubleshooting.md).

## Dependencies and store

- `package.lock` is the source-dependency pin list (11 entries; see [security.md](security.md)).
- The Blood compiler/std-store (`~/.blood` or the CI-installed directory) is **not** vendored in this repository; `toolchain.lock` pins the official `blood-0.0.28-linux-x86_64.tar.gz` archive SHA-256, CI verifies it against both the release `SHA256SUMS.txt` and `toolchain.lock`, and checks `blood --version`. Local builds must use the same Blood `0.0.28` release archive.
- Blood `0.0.28` stores workspace caches under the user cache (`~/.cache/blood` or `$BLOOD_CACHE_DIR`) instead of `<repo>/.blood/`; legacy repository-local `.blood/` directories are ignored. Set `BLOOD_DB` if an explicit store location is required.
- If a fresh environment reports a missing package provenance receipt, run `blood pkg fetch` with the same XDG/store environment used for the build (or use the pinned CI store).
- Releases are Linux x86-64-v3 only. The release archive and bootstrap downloader are
  SHA-256 pinned by `release.lock` and verify against fixed host `/usr/bin/sha256sum`;
  catalog manifest/artifact network locations remain denied. Checksums are not signatures.

<!-- release-metrics:start -->
**Release metrics** (generated by `scripts/regen_release_metrics.py`; do not edit):

- Release: `0.1.0` (`stable`, `linux-x86_64-v3`); archive `harness-0.1.0-linux-x86_64-v3.tar.gz` — 19,744,485 bytes, SHA-256 `ff32d7369dec1d7acdea72e642f55cd9830f373d4eb6e0a2f138fd83fd41e723`; `release.lock` SHA-256 `a3530c608bc51402306555ce948f49d5e76b545d08a5eadc0718fcf3d080f03c`
- Caps: `harness` ≤ 2,883,584 B, `harness-acp` ≤ 3,670,016 B, `harness-runtime` ≤ 6,815,744 B, LOC ≤ 200,000 code lines
- Binaries: `harness` 2,815,336 B (`e1eb51fe78e36460122386e20504624cfe4abea4584e801cfd8f016ffb952a11`), `harness-runtime` 6,620,904 B (`09590a40ecfc051529a68fb6d6e98059f8ca727ff58c8175e31841a45dde129a`), `harness-acp` 3,540,968 B (`2220c0b3edaf8ba8889fc47942113a1ffd87055a674d992318c65a35a149fecb`), `harness-manager` 4,561,080 B (`a648ce98f9f59e31da2ee1a22b4cb49c12b71433283bee46a4bb7bf317a2d3e0`), `harness-native` 3,451,272 B (`2ad6f310e38d742d42d3242ff58fe1267253c9ff35afc7c6500de451367c9fa9`)
- LOC: 193,846 code lines across 484 files (production 133,367, tests 60,479; Blood 146,965, Python 44,744, Shell 1,175, C 962); LOC ceiling 200,000 code lines
- Gate: 96/96 records passed; debug tests 1,242/1,242 (875 executed, 367 cached); release tests 1,233/1,233; lint rc 0, 8,447 visible advisories
- Checks: reproducibility 310; bootstrap integration 74; parity 139 rows (132 complete, 7 external); closure audit 20 checks/0 failures; platform matrix 32
<!-- release-metrics:end -->
