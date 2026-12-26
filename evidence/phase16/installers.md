# Distribution installers and release evidence (Phase 16)

Row: `distribution.installers`. Scope: installer/release distribution artifacts
only; installer/manager Blood behavior and parity files are owned elsewhere.

## Delivered artifacts

- **POSIX bootstrap** (`bootstrap.sh`): pinned archive acquisition from HTTPS or
  exact loopback HTTP (`/usr/bin/curl` with `--proto`, redirect restriction),
  local pinned archive via `--archive`, offline mode via `--offline` resolving
  the archive beside `--lock` (no URL fetch), fixed `/usr/bin/sha256sum`
  verification, archive member validation (absolute paths, `..` traversal,
  symlinks/hardlinks/special files), `components.json` metadata checks and
  catalog SHA-256 verification, lock version/platform/channel validation,
  Linux x86-64-only host gate, staged replacement with rollback on installer
  failure or interruption (including removing a partial fresh prefix).
- **PowerShell bootstrap** (`install.ps1`, PowerShell 7+): mirrors the POSIX
  bootstrap (`-Lock`, `-Url`, `-Archive`, `-Offline`, `-Prefix`, `--`
  installer args), fixed `/usr/bin/tar`, `Get-FileHash` SHA-256 verification,
  `Invoke-WebRequest -MaximumRedirection 0 -NoProxy`, URL policy, archive
  member validation, full `components.json` checksum/size verification,
  catalog `SHA256SUMS` verification, staging/backup/rollback, fail-closed
  non-Linux/non-x64 rejection.
- **Deterministic bundler** (`bench/release_bundle.sh`): explicit
  `LC_ALL=C`-sorted member list (components manifest last), fixed tar
  metadata (`mtime=0`, owner/group `0`, numeric owner), `gzip -n -9`, and
  generated `components.json` listing every archived file's path, SHA-256,
  byte size, component kind/required flag, version/channel/platform.
- **Pinned lock** (`release.lock`): `version=0.1.0`, `platform=linux-x86_64-v3`,
  `channel=stable`, archive name, SHA-256
  `98433e24fd08d3e22b5887a6df8860f8b99a27a151e8b13837bf9fe02763fe0b`,
  and HTTPS release URL.
- **Optional component manifest** (`components.json` inside the archive):
  required `core` (5 binaries), `helpers` (9 binaries), `catalog` (5 files),
  `license` (1 file); optional/selectable `rpc`, `tool`, `codemode`,
  `tool-echo`, `sdk-demo` (`required: false`, `kind: optional-component`).
  Bootstraps do not require the optional binaries; the installer selects
  profiles/plugins.
- **Platform package manager templates** under `scripts/packaging/`:
  `homebrew/harness.rb`, `aur/PKGBUILD`, and `debian/build-deb.sh` (local
  offline `.deb` build using an already-downloaded verified archive and
  `dpkg-deb` with `SOURCE_DATE_EPOCH=0`). All pins match `release.lock`; none
  are published to public registries.
- **Documentation**: `docs/installation.md` (offline/local installs,
  PowerShell bootstrap, release channels/versions, component manifest schema,
  package-manager templates) and `docs/ci.md` (published release workflow and
  reproducibility checks).
- **Published-release workflow** (`.github/workflows/release.yml`): tag/lock
  match on `v<version>`, pinned Blood/toolchain setup, full release gate,
  reproducibility checks, explicit bootstrap integration, staged
  archive/`SHA256SUMS`/`release.lock`/`components.json`/manifest assets with
  digest re-check, naming audit, and `gh release create`/`upload` on tag push
  (or manual dispatch with `publish=true` on a tag ref).
- **Tests**: `tests/release_reproducibility.py` (reproducible bundle, lock,
  archive layout/header, manifest coverage/hashes, script/packaging/workflow
  static checks) and expanded `tests/bootstrap_integration.py` (loopback,
  local `--archive`, `--offline`, local-catalog plugin install, missing/
  mismatched manifest, non-stable channel, checksum/symlink/traversal
  rejections, no-HTTP local assertions, clean tmp HOME/XDG default prefix,
  fresh-prefix and existing-prefix interruption rollback).

## Verification run

Archive: `harness-0.1.0-linux-x86_64-v3.tar.gz`, **14,735,747 bytes**, SHA-256
`98433e24fd08d3e22b5887a6df8860f8b99a27a151e8b13837bf9fe02763fe0b`, matching
`release.lock`.

```sh
python3 tests/release_reproducibility.py --project . \
  --output evidence/phase16/release-reproducibility.json
# ok: 295 release reproducibility checks
# notes: powershell_runtime=unavailable

sh bench/release_bundle.sh /tmp/harness-0.1.0-linux-x86_64-v3.tar.gz
python3 tests/bootstrap_integration.py --project . \
  --archive /tmp/harness-0.1.0-linux-x86_64-v3.tar.gz --lock release.lock \
  --output evidence/phase16/clean-room-install.json
# ok: 74 bootstrap checks

sh -n bootstrap.sh bench/release_bundle.sh scripts/packaging/debian/build-deb.sh
bash -n scripts/packaging/aur/PKGBUILD
ruby -c scripts/packaging/homebrew/harness.rb
python3 -c "import yaml; yaml.safe_load(open('.github/workflows/release.yml'))"
python3 tests/naming_audit.py ./harness
# ok: naming audit clean over 474 tracked text/commit/CLI inputs
```

Observed results:

- Two consecutive `bench/release_bundle.sh` builds are byte-identical and match
  `release.lock`; gzip header mtime/filename flags are clear; archive members
  have fixed metadata and deterministic order; `components.json` covers every
  archived file except itself exactly once with matching SHA-256 and bytes.
- `tests/bootstrap_integration.py`: 74 checks passed in isolated tmp
  HOME/XDG/TMP; local/offline paths issued no HTTP requests; loopback download,
  local-catalog plugin install (`echo@1.0.0`), manifest/channel/checksum/member
  rejection, rollback on installer failure, and existing/fresh interruption
  rollback all passed.
- Static checks: POSIX `sh -n`, PKGBUILD `bash -n`, Homebrew formula
  `ruby -c` (Syntax OK), release workflow YAML parse, and static delimiter/
  token review of `install.ps1` all passed. Naming audit clean.

## Honest gaps and limits

- **PowerShell runtime not executed.** `pwsh`/`powershell` is unavailable on
  this verification host. `install.ps1` was written with a syntax review and
  statically validated by `tests/release_reproducibility.py` (delimiter/string
  balance and required/forbidden token checks); no PowerShell runtime
  execution is claimed. A host with PowerShell 7+ should run the two documented
  `pwsh ./install.ps1 ...` smoke commands before claiming runtime closure.
- **Published workflow not run on GitHub-hosted runners.** `.github/workflows/release.yml`
  was YAML/step-syntax checked and its commands were exercised locally, but no
  actual GitHub Actions run or GitHub release publication occurred from this
  offline workstation. The public release URL in `release.lock` is an external
  publication step.
- **No package-registry publication.** Homebrew/AUR/Debian files are pinned
  templates only; no tap, AUR upload, PPA, or signed package exists. `dpkg-deb`
  is not installed on this host, so `scripts/packaging/debian/build-deb.sh` was
  syntax-checked/static-reviewed but not executed to produce a `.deb`.
- **Platform matrix.** Only `linux-x86_64-v3` archives are published and
  accepted; Windows/macOS/Linux-arm64/Termux and beta/nightly channels remain
  unclaimed and fail closed in the bootstraps. Checksums are not signatures.
- **Lock is tied to built binaries.** `release.lock` pins the archive built from
  the binaries present at this verification run. If Blood sources change and
  the release binaries are rebuilt, rerun `bench/release_bundle.sh`, update
  `release.lock` plus the packaging template pins, and regenerate
  `evidence/phase16/release-reproducibility.json` and
  `evidence/phase16/clean-room-install.json`.
