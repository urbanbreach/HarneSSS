# Documentation coverage review (Phase 17)

Contracts and migration:

- `docs/contracts-v2.md` defines additive v2 contracts for core/session,
  provider, RPC, headless JSONL, session, CLI, tools, extension/Code Mode, MCP,
  and ACP v1 compatibility, plus migration records from 0.1.0.
- `docs/contracts.md` remains the frozen v1 baseline.
- `docs/parity.md` / `docs/parity.json` are the live manifest and status source
  of truth (`verify-contracts-v2.py` passes with 130 rows, 0 failures).

Topic coverage matrix:

| Topic | Document |
|---|---|
| Parity status | `docs/parity.md`, `docs/parity.json` |
| Providers and auth | `docs/providers-auth.md` |
| Installer and features | `docs/installer.md`, `docs/profiles.md` |
| Blood tools/backends | `docs/blood-tools.md`, `docs/backends.md` |
| Extensions and SDK | `docs/extensions.md`, `docs/plugin-authoring.md`, `docs/sdk.md` |
| Packages | `docs/packages.md` |
| Skills, prompts, context, themes | `docs/content.md` |
| Code Mode | `docs/codemode.md` |
| MCP | `docs/mcp.md` |
| Sessions and permissions | `docs/sessions.md`, `docs/permissions.md` |
| CLI/RPC | `docs/cli.md` |
| TUI and keybindings | `docs/tui.md` |
| Platform and installation | `docs/platform.md`, `docs/installation.md` |
| Security | `docs/security.md`, `evidence/phase17/crypto-review.md` |
| Benchmarking | `docs/benchmarking.md`, `evidence/phase17/benchmark/` |
| Troubleshooting | `docs/troubleshooting.md` |
| CI | `docs/ci.md` |
| Configuration | `docs/configuration.md` |

All pages above exist and are linked from `README.md` (quick-start and
documentation index). Each page states current behavior and explicit remaining
parity boundaries rather than claiming unfinished features.
