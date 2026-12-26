# Deterministic release archive evidence (Phase 17 / Phase 16 distribution)

`bench/release_bundle.sh` builds a deterministic GNU tar + `gzip -n` archive
from an explicitly `LC_ALL=C`-sorted member list with fixed mtime/owner modes
(`--mtime='@0' --owner=0 --group=0 --numeric-owner`). The current archive bundles:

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

Current archive: **12,469,455 bytes**, SHA-256
`f7b6ba07950e6e329b5ebfad672112afdf5e15892d2f4ad0ed81ed7b26f37b42`,
matching `release.lock` (version `0.1.0`, platform `linux-x86_64-v3`, channel
`stable`).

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
  --archive /tmp/harness-0.1.0-linux-x86_64-v3.tar.gz --lock release.lock \
  --output evidence/phase16/clean-room-install.json
```

Observed: two consecutive bundle builds are byte-identical and match
`release.lock`; the manifest lists every archived file exactly once with matching
SHA-256/size; **303 release reproducibility checks** passed (archive layout,
gzip header, manifest, script/packaging/workflow static review); bootstrap
integration passed **74 checks** (HTTPS/loopback download, local `--archive`,
`--offline`, local-catalog plugin install, checksum/manifest/channel rejection,
traversal/symlink/hardlink/FIFO rejection, clean-HOME dry-run/install/idempotence,
installer failure rollback, existing-prefix and fresh-install interruption
rollback). The clean-HOME report is saved at
`evidence/phase16/clean-room-install.json`; scope and gaps are in
`evidence/phase16/installers.md`.
