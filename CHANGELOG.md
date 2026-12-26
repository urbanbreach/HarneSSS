# Changelog

## [0.1.0] - 2026-12-26

### Added

- `harness version [--json]`, `-v`, and `harness changelog [--json]` surfaces consistent with `--version`, `status --json`, and installer state.
- `--agent-dir DIR` (and `HARNESS_AGENT_DIR`) to isolate configuration, extensions, packages, content, MCP state, and sessions under one directory.
- Top-level `install SOURCE` package-source separation; installer flags remain the composition wizard and mixed invocations fail closed.
- Package-aware top-level `remove`/`uninstall`, `list --packages`, and `config --inspect [--json]`.
- `harness update` self-check/self-update boundary (`--self`, `--check`, `--force`), installed-package updates from recorded sources or catalog (`--extensions`, `--catalog`), and `--all`.
- `harness doctor --json` package payload/config health (`package_issues`) and user config validation.
