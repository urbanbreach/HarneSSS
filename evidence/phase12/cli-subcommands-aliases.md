# CLI subcommand aliases

Top-level `harness list`, `config`, `remove`, `uninstall`, and `update` forward
to the existing manager-owned extension operations with arguments preserved:

- `list` -> `extension discover`
- `config` -> `extension config`
- `remove` / `uninstall` -> `extension remove`
- `update` -> `extension update`

Exit codes and output match the explicit `harness extension ...` forms.
`tests/extension_integration.py` verifies alias usage errors, missing-remove
parity, empty JSON listing parity, and update usage.

The existing `harness install` remains the installer composition wizard;
source-based package management, self-update, and `--agent-dir` remain under
`cli.subcommands` and `packages.management`.
