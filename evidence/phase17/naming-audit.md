# Naming audit (Phase 17)

Gate: `tests/naming_audit.py` scans working-tree + tracked text inputs
(source, fixtures, tests, docs, lockfiles, catalog manifests), all commit
messages, `--help`/`--version` output, and TUI branding anchors. Forbidden
product-name tokens are stored only as SHA-256 digests, so this gate itself
contains no third-party names. Historical external captures under
`evidence/phase1..phase7` and vendored upstream source identifiers are
excluded; all new source, docs, fixtures, tests, and commits are in scope.

Current run:

```sh
python3 tests/naming_audit.py ./harness
# ok: naming audit clean over 5523 tracked text/commit/CLI inputs
```

Host-local benchmark captures under `evidence/phase17/performance/scorecard/`
and `evidence/phase17/release-gate/startup/` are excluded as external
reference-tool output (their recorded binary paths/help text are not HarneSSS
source, fixtures, docs, or branding).

Assertions include: version output is `harness 0.1.0`; help output begins
`HarneSSS`; TUI draw/run branding contains the HarneSSS wordmark and title.
No forbidden token or phrase was found.
