# Deterministic release archive evidence (Phase 17 / Phase 16 distribution)

`bench/release_bundle.sh` builds a deterministic GNU tar + `gzip -n` archive
from an explicitly `LC_ALL=C`-sorted member list with fixed mtime/owner modes
(`--mtime='@0' --owner=0 --group=0 --numeric-owner`). The canonical archive bundles:

- core: `harness`, `harness-runtime`, `harness-manager`, `harness-acp`,
  `harness-native`
- official helpers: `harness-find`, `harness-find-fd`, `harness-json`,
  `harness-json-jq`, `harness-pick`, `harness-pick-fzf`, `harness-diff`,
  `harness-web-search`, `harness-echo`
- official optional components (selectable by the installer, not required by
  bootstrap): `harness-rpc`, `harness-tool`, `harness-codemode`,
  `harness-tool-echo`, `harness-sdk-demo`
- catalog (`catalog/SHA256SUMS` + echo/web-search plugin artifacts) and LICENSE
- generated `components.json` component manifest (every archived file's path,
  SHA-256, and byte size; version/channel/platform metadata; core/helpers/
  catalog/license required; optional components marked `required: false`)

Current canonical archive: **15,223,450 bytes**, SHA-256
`132b8e8e6d38e81b2453c70adb575d8f493ed8804e86b221faf4d8ecf8ad0865`,
matching `release.lock` (version `0.1.0`, platform `linux-x86_64-v3`, channel
`stable`) and both Homebrew/AUR packaging pins. This re-cut archive supersedes
the historical Phase 17 baseline archive (13,157,699 bytes, SHA-256
`7a84c1c9c1c830109b8e7f38cfc5842773f0b10598bbe080cee24caa99698ab7`), the
prior interim re-cut (`04b4e639...`, 15,222,367 bytes), and the prior final
`b03a6bcb...` re-cut (15,221,882 bytes) after the TUI marker/Escape,
stalled-refresh cancellation, extension descriptor discovery, and
glibc-dynamic native search fixes.

Fresh-gate note: the `evidence/phase17/release-gate/` artifacts now contain a
fresh post-increment full-gate pass of **84/84 records**
(`evidence/phase17/release-gate/logs/gate-status.json`), including check/lint,
debug 1028/1028 and release 1019/1019 tests, binary caps, LOC 149,253/155,000,
search A/B within 1.05, startup/idle-RSS/cold-cache, contract freeze,
clean-room 58 checks + 196 ACP checks, archive/lock bundle pin, and bootstrap
integration 74 checks.

`bootstrap.sh` validates the lock's version/platform/channel, verifies the archive
checksum before extraction, rejects absolute/parent-traversal/symlink/hardlink/
special members, requires and checks `components.json` metadata plus catalog
checksums, stages and swaps the prefix with rollback, and invokes
`harness install`. Local `--archive` and lock-adjacent `--offline` modes use a
pinned local archive without network access, and `--catalog PATH` remains a
local verified catalog source; network catalog/artifact locations stay denied.
`install.ps1` mirrors the bootstrap for PowerShell 7 (static review only where
`pwsh` is unavailable; see `evidence/phase16/installers.md`).

Verification:

```sh
bench/release_bundle.sh /tmp/harness-0.1.0-linux-x86_64-v3.tar.gz
python3 tests/release_reproducibility.py --project . \
  --output evidence/phase16/release-reproducibility.json
python3 tests/bootstrap_integration.py --project . \
  --archive evidence/phase17/release-gate/release/harness-0.1.0-linux-x86_64-v3.tar.gz \
  --lock release.lock \
  --output evidence/phase17/release-gate/bootstrap-integration.json
```

Observed: two consecutive bundle builds are byte-identical and match
`release.lock` (canonical SHA-256
`132b8e8e6d38e81b2453c70adb575d8f493ed8804e86b221faf4d8ecf8ad0865`); the
manifest lists every archived file exactly once with matching SHA-256/size;
**303 release reproducibility checks** passed (archive layout, gzip header,
manifest, script/packaging/workflow static review); regenerated bootstrap
integration passed **74 checks** against the canonical archive and lock
(`evidence/phase17/release-gate/bootstrap-integration.json`: `archive_sha256`
`132b8e8e...`, `archive_bytes` 15,223,450, `lock_sha256`
`f5def45ad014fbcef9dded91d7c90666a523e8b19e28390d5ab777058a556130`), covering
HTTPS/loopback download, local `--archive`, `--offline`, local-catalog plugin
install, checksum/manifest/channel rejection, traversal/symlink/hardlink/FIFO
rejection, clean-HOME dry-run/install/idempotence, installer failure rollback,
existing-prefix and fresh-install interruption rollback. The historical
clean-HOME report is at `evidence/phase16/clean-room-install.json`; scope and
gaps are in `evidence/phase16/installers.md`.
