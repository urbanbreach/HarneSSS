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

Current canonical archive: **19,753,458 bytes**, SHA-256
`35b039c330774d0d57dd0683df8c0151021c76e68e0ea24a4c319ebc8c5ad958`,
matching `release.lock` (version `0.1.0`, platform `linux-x86_64-v3`, channel
`stable`, lock SHA-256
`61d65be1a670f771c91100f399a84ef09f349d3f457c2cac134f9b8b3ecc09c6`) and
both Homebrew/AUR packaging pins. This final release-gate archive supersedes
all earlier re-cuts, including the interim 15,847,846-byte
`7129d9cef238...` archive, the prior final 15,223,450-byte
`132b8e8e6d...` archive, the interim re-cut (`04b4e639...`, 15,222,367 bytes),
the `b03a6bcb...` re-cut (15,221,882 bytes), and the historical Phase 17
baseline archive (13,157,699 bytes, SHA-256
`7a84c1c9c1c830109b8e7f38cfc5842773f0b10598bbe080cee24caa99698ab7`).
The final gate includes the verifier-driven fixes: launcher resolved-path
return through `/proc/self/fd` with parent-symlink test, fail-closed
malformed/unreadable catalog sources, retryable ClosedSession native HTTP
framing/EOF errors sharing one timeout deadline, fail-closed late extension
lock during extension-free ask steps, and curl fallback credential protection
regression coverage.

Fresh-gate note: the `evidence/phase17/release-gate/` artifacts now contain the
final full-gate pass of **96/96 records**
(`evidence/phase17/release-gate/logs/gate-status.json`), including check/lint
rc 0 with 8,447 visible advisories, debug 1242/1242 (1,130 executed, 71 cached)
and release 1233/1233 tests, binary caps, LOC 193,845/200,000 across 484 files,
search A/B within 1.05, startup/idle-RSS/cold-cache, contract freeze over 139
parity rows, clean-room 58 checks + 206 ACP checks, archive/lock bundle pin,
and bootstrap integration 74 checks.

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
`35b039c330774d0d57dd0683df8c0151021c76e68e0ea24a4c319ebc8c5ad958`); the
manifest lists every archived file exactly once with matching SHA-256/size;
**303 release reproducibility checks** passed (archive layout, gzip header,
manifest, script/packaging/workflow static review); regenerated bootstrap
integration passed **74 checks** against the canonical archive and lock
(`evidence/phase17/release-gate/bootstrap-integration.json`: `archive_sha256`
`35b039c3...`, `archive_bytes` 19,753,458, `lock_sha256`
`61d65be1a670f771c91100f399a84ef09f349d3f457c2cac134f9b8b3ecc09c6`), covering
HTTPS/loopback download, local `--archive`, `--offline`, local-catalog plugin
install, checksum/manifest/channel rejection, traversal/symlink/hardlink/FIFO
rejection, clean-HOME dry-run/install/idempotence, installer failure rollback,
existing-prefix and fresh-install interruption rollback. The historical
clean-HOME report is at `evidence/phase16/clean-room-install.json`; scope and
gaps are in `evidence/phase16/installers.md`.

<!-- release-metrics:start -->
**Release metrics** (generated by `scripts/regen_release_metrics.py`; do not edit):

- Release: `0.1.0` (`stable`, `linux-x86_64-v3`); archive `harness-0.1.0-linux-x86_64-v3.tar.gz` — 19,753,458 bytes, SHA-256 `35b039c330774d0d57dd0683df8c0151021c76e68e0ea24a4c319ebc8c5ad958`; `release.lock` SHA-256 `61d65be1a670f771c91100f399a84ef09f349d3f457c2cac134f9b8b3ecc09c6`
- Caps: `harness` ≤ 2,883,584 B, `harness-acp` ≤ 3,670,016 B, `harness-runtime` ≤ 6,815,744 B, LOC ≤ 200,000 code lines
- Binaries: `harness` 2,817,128 B (`224c78610549bfb79b8e9c687971576c21240cb7a868cde4698bcdf88240f3fb`), `harness-runtime` 6,621,608 B (`b7525ac8f1c7385f070eb2cc8b2adbd09d90c6505254cf5a0d53243097d1fc7d`), `harness-acp` 3,543,976 B (`7899bad9c9f3e87ef4cae5b83d038ed02e359b9f860bee8b9b4e8bcc75a88af1`), `harness-manager` 4,564,712 B (`3d1a6b1489f0f220d0901333fe7b2076b9931df5e399926816bf7b947c376058`), `harness-native` 3,453,080 B (`d7fbfc29143a3de8540b5e16334c75caa9d219762c0c6a1ef3cb53b87a6be2ee`)
- LOC: 193,845 code lines across 484 files (production 133,371, tests 60,474; Blood 146,964, Python 44,744, Shell 1,175, C 962); LOC ceiling 200,000 code lines
- Gate: 96/96 records passed; debug tests 1,242/1,242 (875 executed, 367 cached); release tests 1,233/1,233; lint rc 0, 8,447 visible advisories
- Checks: reproducibility 310; bootstrap integration 74; parity 139 rows (132 complete, 7 external); closure audit 20 checks/0 failures; platform matrix 32
<!-- release-metrics:end -->
