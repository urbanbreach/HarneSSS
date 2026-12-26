# Installer

`harness install` plans, validates, and applies component selection. A
positional source argument routes to package management
(`harness package install`); installer flags take no source argument and a
mixed invocation fails closed with exit 2. `--agent-dir DIR` isolates all
installer state. `harness doctor --json` additionally reports package payload,
manifest, and config health in `package_issues`; `harness config --inspect`
shows installer and package state without secrets.

```sh
harness install --dry-run --json --profile recommended
harness install --yes --profile custom --set search=native --tool find=native
harness install --yes --profile minimal --plugin echo@1.0.0
harness doctor --json
harness status --json
```

## Flags

- `--dry-run`, `--json`, `--yes`, `--trust-project`
- `--profile minimal|recommended|full-parity|blood-only|classic|custom`
- `--set`, `--feature`, `--tool` (capability=backend selectors)
- `--plugin ID@VERSION` with pinned hashes
- `--catalog PATH` (local/verified source; network catalog URLs are denied)

## Behavior

The installer detects existing tools and version requirements, verifies exact
manifest/artifact hashes, writes mode-0600 config and extension lock state,
installs transactionally, is idempotent on repeat, and rolls back failed
applies. Disabled or missing components fail closed; `doctor --json` reports
missing/misconfigured components and config/permission issues. Without explicit
flags on a TTY (delegated with interactive stdio preserved), `install` opens a
branded questionnaire asking for profile (`minimal`, `recommended`,
`full-parity`, `custom`), each capability tool/backend and version requirement,
official feature/plugin selections, and provider setup, then prints a
purpose/footprint/startup/RSS/dependency/trust summary before confirmation. `bootstrap.sh` verifies
the pinned release archive checksum and archive member safety before extraction,
then invokes the installer.

## Current boundaries

Per-component exact byte sizes and selective optional-helper materialization
from the release archive are tracked in `docs/parity.md`.
