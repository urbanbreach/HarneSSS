# Phase 11 installer mechanics evidence

- Installer flags (`--dry-run`, `--json`, `--yes`, `--profile`, `--set`,
  `--feature`, `--tool`, `--plugin`, `--catalog`, `--trust-project`) parse
  strictly and select capability backends/plugins without interactive prompts.
- Tool detection, version requirements, hash/manifest verification,
  transactional immutable installs, mode-0600 config and lock writes,
  idempotent reinstall, failed-update/config-commit rollback, and project trust
  controls are exercised by `tests/installer_integration.py` (164 checks).
- `harness doctor --json` reports missing/mismatched/misconfigured installer,
  plugin, config, and capability components; `app/installer_defaults.blood`,
  `app/installer_presence.blood`, and `app/status.blood` cover installer/status
  parsing and status schema stability.
- Disabled/missing components fail closed through runtime/config checks.
- Interactive TTY `harness install` (delegated with stdio preserved) opens the
  HarneSSS-branded questionnaire for profiles (`minimal`, `recommended`,
  `full-parity`, `custom`), capability backends/tool versions, feature/plugin
  selection, and provider setup, then shows a purpose/footprint/startup/RSS/
  dependency/trust summary before confirmation. `tests/installer_wizard_pty.py`
  exercises the flow and verifies aborted runs write no state.

Verification:

```sh
python3 tests/installer_integration.py ./harness
blood test app/installer_defaults.blood app/installer_presence.blood app/status.blood
```
