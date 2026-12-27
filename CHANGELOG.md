# Changelog

## [0.1.0] - 2026-12-26

### Added

- Built-in Stencil (OMP Pass) OAuth provider preset (`harness auth oauth login stencil`), `stencil` provider profile with bearer auth and per-family wire routing, and seeded Stencil chat models in the bundled catalog.
- Bundled catalog expanded to the complete pinned reference snapshot: 1,980 base models across 44 providers plus 17 Stencil models, including classifier and image model types; built-in OAuth presets for Anthropic, OpenRouter, Radius, Kimi Coding, xAI, Meta, GitHub Copilot, and Google AI Ultra; TUI `/login` account-vs-API-key chooser.
- RPC additive surface: `cycle_thinking_level`, `bash`/`abort_bash` streaming and context injection, `export_html`, `new_session`, `switch_session`, `fork`, `clone`, `get_fork_messages`, `get_entries`, dynamic `get_commands` metadata, and `select`/`confirm`/`input`/`editor` plus fire-and-forget extension UI methods.
- Expanded Blood SDK embedding surface, remote git and npm package sources with reference manifest import, share destinations (`radius`/`gist`), Code Mode `models.classify()`/`model.generateImages()`/`model.getModelOfType` helpers, session JSONL `/import`, and `/debug`/`/bug`/`/llama` TUI flows.
- Reference keybinding action IDs (all 90 recognized, flat and versioned formats), compatible settings parsing/merge (`defaultTools`, display, TUI mode, shell, thinking, scoped models, share destination), context discovery (`AGENTS.override.md`, `CLAUDE.md`, user agent directory, ancestors), and native clipboard fallback (Wayland/X11/Termux).
- Extension hooks expanded to 53 canonical events, host-context callbacks (`context`, `session`, `model`, `tools`, `cwd`), and API v2 bidirectional callbacks/notifications/streaming wired through runtime calls.
- `--prompt-template PATH` and `--skill PATH` explicit resource flags (repeatable, fail-closed).
- Parity manifest distinguishes 123 locally verified complete rows from 7 external-only rows (macOS, Windows, Termux, hosted arm64/CI, registry publication); contracts verifier and executable parity surface inventory updated.
- `harness version [--json]`, `-v`, and `harness changelog [--json]` surfaces consistent with `--version`, `status --json`, and installer state.
- `--agent-dir DIR` (and `HARNESS_AGENT_DIR`) to isolate configuration, extensions, packages, content, MCP state, and sessions under one directory.
- Top-level `install SOURCE` package-source separation; installer flags remain the composition wizard and mixed invocations fail closed.
- Package-aware top-level `remove`/`uninstall`, `list --packages`, and `config --inspect [--json]`.
- `harness update` self-check/self-update boundary (`--self`, `--check`, `--force`), installed-package updates from recorded sources or catalog (`--extensions`, `--catalog`), and `--all`.
- `harness doctor --json` package payload/config health (`package_issues`) and user config validation.
