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

Current canonical archive: **19,742,693 bytes**, SHA-256
`57f3cc10b831c2b0d9e1efb5ac9f6b71d5ebf4134ab208bacb6749726e8d5681`,
matching `release.lock` (version `0.1.0`, platform `linux-x86_64-v3`, channel
`stable`, lock SHA-256
`63ffb3085dc06b4c1c6364a8992fc059b42958114ecba6bb6db339dce7d9144f`) and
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
rc 0 with 8,447 visible advisories, debug 1242/1242 (875 executed, 367 cached)
and release 1233/1233 tests, binary caps, LOC 193,848/200,000 across 484 files,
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
`57f3cc10b831c2b0d9e1efb5ac9f6b71d5ebf4134ab208bacb6749726e8d5681`); the
manifest lists every archived file exactly once with matching SHA-256/size;
**310 release reproducibility checks** passed (archive layout, gzip header,
manifest, script/packaging/workflow static review); regenerated bootstrap
integration passed **74 checks** against the canonical archive and lock
(`evidence/phase17/release-gate/bootstrap-integration.json`: `archive_sha256`
`57f3cc10...`, `archive_bytes` 19,742,693, `lock_sha256`
`63ffb3085dc06b4c1c6364a8992fc059b42958114ecba6bb6db339dce7d9144f`), covering
HTTPS/loopback download, local `--archive`, `--offline`, local-catalog plugin
install, checksum/manifest/channel rejection, traversal/symlink/hardlink/FIFO
rejection, clean-HOME dry-run/install/idempotence, installer failure rollback,
existing-prefix and fresh-install interruption rollback. The historical
clean-HOME report is at `evidence/phase16/clean-room-install.json`; scope and
gaps are in `evidence/phase16/installers.md`.

<!-- release-metrics:start -->
**Release metrics** (generated by `scripts/regen_release_metrics.py`; do not edit):

- Release: `0.1.0` (`stable`, `linux-x86_64-v3`); archive `harness-0.1.0-linux-x86_64-v3.tar.gz` — 19,742,693 bytes, SHA-256 `57f3cc10b831c2b0d9e1efb5ac9f6b71d5ebf4134ab208bacb6749726e8d5681`; `release.lock` SHA-256 `63ffb3085dc06b4c1c6364a8992fc059b42958114ecba6bb6db339dce7d9144f`
- Caps: `harness` ≤ 2,883,584 B, `harness-acp` ≤ 3,670,016 B, `harness-runtime` ≤ 6,815,744 B, LOC ≤ 200,000 code lines
- Binaries: `harness` 2,814,856 B (`fbd527e3df9557c5b92bd5fbecff275ae46a926974eed68017f8bfdb5ab14f73`), `harness-runtime` 6,621,128 B (`5031f249747410a21e845fd881edc03f958656ed978096cdf15b23e195eff5e8`), `harness-acp` 3,540,520 B (`19676cc1819766526114330dca2c4f1b77dea6ebec18d2207d918b8098e18dd3`), `harness-manager` 4,560,616 B (`b67df6807d4bf8497f6d2b4eb53ec3a1ce4672defaaa9d1c20a00dfebe6ab9d2`), `harness-native` 3,450,856 B (`764f66ee52e563615bee7566fefce816c73aa509a70e5a35e98ba82de297c079`)
- LOC: 193,848 code lines across 484 files (production 133,364, tests 60,484; Blood 146,967, Python 44,744, Shell 1,175, C 962); LOC ceiling 200,000 code lines
- Gate: 96/96 records passed; debug tests 1,242/1,242 (875 executed, 367 cached); release tests 1,233/1,233; lint rc 0, 8,447 visible advisories
- Checks: reproducibility 310; bootstrap integration 74; parity 139 rows (132 complete, 7 external); closure audit 20 checks/0 failures; platform matrix 32
<!-- release-metrics:end -->
