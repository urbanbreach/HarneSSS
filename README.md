# HarneSSS

HarneSSS is a small native coding-agent harness written in [Blood](https://github.com/anomalyco/blood). It provides a full-screen differential TUI with markdown rendering, themes, and interactive pickers, a scriptable headless `ask`/`resume` interface, an ACP v1 stdio server, and installable plugins/backends behind a thin native core. It is designed for fast startup and a small binary footprint while keeping tool execution, project trust, credentials, and extensions explicit and fail-closed.

This tree contains the HarneSSS **0.1.0** release baseline (Phase 7) plus parity work through Phases 8–17 and the final extras increment: multi-tool/retry/usage/compaction/session/headless updates, provider catalog and auth CLI, Blood tool schemas, extension API v3 with host actions, dynamic registry (including flags, pending Code Mode namespaces, and entry/markdown/component renderers), inter-extension events, host-mediated canvas/component/overlay UI, authoring CLI, TypeScript/Node and Python SDKs, RPC mode, the Psychoscript Code Mode helper, and the MCP client foundation. It is **not** a cloud platform, sandbox, or multi-agent system. See [PLAN.md](PLAN.md) for scope, [docs/decisions.md](docs/decisions.md) for measured decisions and accepted limitations, and [evidence/phase7/release-acceptance/README.md](evidence/phase7/release-acceptance/README.md) for the 0.1.0 release gate. Feature status is tracked in [docs/parity.md](docs/parity.md) and [docs/parity.json](docs/parity.json), with phase evidence under [evidence/](evidence/) and additive contract changes in [docs/contracts-v2.md](docs/contracts-v2.md).

## Supported matrix

| Platform | Architecture | Status |
|---|---|---|
| Linux | x86-64-v3 (glibc) | **Supported and tested** (the only CI and release target); release/helper binaries are static musl except the glibc-dynamic manager |
| macOS | arm64 | Not claimed; planned later |
| Linux | arm64 | Not claimed; planned later |
| Windows | x86-64 | Experimental in Blood, not claimed by HarneSSS |

The CI matrix and release checks cover **Linux x86-64-v3 only**. Do not deploy or claim other platforms until they are built and tested there.

## Build from source

Prerequisites: Blood `0.0.24` with its matching std-store, Clang 16+, `make`/a C compiler, Python 3, and Linux x86-64-v3. The lockfile `package.lock` pins all Blood source dependencies; see [docs/installation.md](docs/installation.md) for the full setup, pinned CI install, and helper-binary builds. Static release builds fetch/build a pinned musl `1.2.6` sysroot with `sh scripts/fetch_musl_sysroot.sh` and export `BLOOD_MUSL_SYSROOT`:

```sh
musl_root=$(sh scripts/fetch_musl_sysroot.sh)
export BLOOD_MUSL_SYSROOT="$musl_root"
blood check
blood test --timeout 20
blood build --target x86_64-unknown-linux-musl --lto full --opt z harness.app.main -o harness
blood build --target x86_64-unknown-linux-musl --lto full --opt z harness.runtime.main -o harness-runtime
blood build --target x86_64-unknown-linux-musl --lto full --opt z harness.acp.main -o harness-acp
# Native search stays glibc dynamic; static-musl made search ~2.2x slower than the A/B baseline.
blood build --lto full --opt z harness.native.main -o harness-native
# Manager intentionally stays glibc dynamic for the test-only LD_PRELOAD interposer.
blood build --lto full --opt z harness.manager.main -o harness-manager
```

The release gate enforces size ceilings for `harness` (≤ 2,097,152 bytes), `harness-acp` (≤ 2,621,440 bytes), and `harness-runtime` (≤ 4,718,592 bytes); `harness-manager` and `harness-native` (both glibc dynamic) are recorded but uncapped (see `docs/decisions.md` for the measured re-baseline). Final measured sizes are `harness` 2,007,024 B (sha256 `030f16d9…`), `harness-runtime` 4,544,624 B (`4df56c85…`), `harness-acp` 2,337,360 B (`9e56eeaf…`), `harness-manager` 3,611,888 B (`a863b9fc…`, glibc dynamic), and `harness-native` 2,660,912 B (`95f6648b…`, glibc dynamic, uncapped). All entries except `harness-manager` and `harness-native` are static musl full-z builds; `harness-manager` is intentionally glibc dynamic so `tests/extension_integration.py`'s `LD_PRELOAD` swap interposer can verify snapshot installation, and `harness-native` stays glibc dynamic because the static-musl build regressed search throughput beyond the A/B gate budget. Optional helpers are built separately (static musl by the gate):

```sh
blood build --target x86_64-unknown-linux-musl --lto full --opt z harness.rpcbox.main -o harness-rpc
blood build --target x86_64-unknown-linux-musl --lto full --opt z harness.toolbox.main -o harness-tool
blood build --target x86_64-unknown-linux-musl --lto full --opt z harness.codemode.main -o harness-codemode
blood build --target x86_64-unknown-linux-musl --lto full --opt z harness.plugin_tools.main -o harness-tool-echo
```

The manager, native helper, backend adapters, plugins, and optional helpers are built on demand or by the gate; see [docs/installation.md](docs/installation.md).

## Quick start

```sh
# Build locally, or use the pinned release bootstrap (downloads/verifies release.lock,
# stages under $XDG_DATA_HOME/harness or $HOME/.local/share/harness, then runs install).
./bootstrap.sh --profile recommended --yes --json

# Or use the built binaries directly:
./harness install --dry-run --json --profile recommended
./harness install --yes --json --profile recommended
./harness doctor --json
./harness status --json

# Configure a provider in $XDG_CONFIG_HOME/harness/config.json (mode 0600)
# or via HARNESS_PROVIDER and HARNESS_{OPENAI,ANTHROPIC}_* environment variables.
./harness ask --json "Summarize this repository"
./harness ask --print --thinking low "Summarize this repository"
./harness --mode json --session demo --continue "Continue the work"
./harness rpc --fake --no-session
./harness providers --json
./harness auth login deepseek deepseek-chat    # API key read from stdin
./harness mcp list --json
./harness tool bread '{"path":"README.md"}' --workspace "$PWD" --json
./harness bgrep --workspace "$PWD" --pattern harness --yes --json
./harness tui
```

Profiles, backend choices, provider configuration, permissions, sessions, plugins, testing, benchmarks, security, and troubleshooting are documented under [docs/](#documentation).

## Documentation

| Topic | Document |
|---|---|
| Frozen v1 contracts (core, TUI, config, session, extension, CLI, ACP) | [docs/contracts.md](docs/contracts.md) |
| Phase 8 contract v2 draft (additive core, provider, session, CLI changes) | [docs/contracts-v2.md](docs/contracts-v2.md) |
| Feature parity manifest, extension v3 rows, and phase status | [docs/parity.md](docs/parity.md) |
| In-process Blood SDK API, TypeScript/Python SDK extras, and extension helpers | [docs/sdk.md](docs/sdk.md) |
| Providers, authentication, models, and current boundaries | [docs/providers-auth.md](docs/providers-auth.md) |
| CLI commands, ask/resume flags, JSONL modes, RPC, export | [docs/cli.md](docs/cli.md) |
| TUI commands, themes, keybindings, and current parity gaps | [docs/tui.md](docs/tui.md) |
| Blood tools (`bread`..`bweb`) and optional classic adapters | [docs/blood-tools.md](docs/blood-tools.md) |
| Extension protocol v1/v2/v3 (actions, registry, flags, events, renderers/canvas, rich UI), CLI, trust, and boundaries | [docs/extensions.md](docs/extensions.md) |
| Packages and component management | [docs/packages.md](docs/packages.md) |
| Skills, prompts, context records, and themes | [docs/content.md](docs/content.md) |
| Psychoscript Code Mode helper, host functions, pending namespaces, limits | [docs/codemode.md](docs/codemode.md) |
| MCP configuration, transports, CLI, and boundaries | [docs/mcp.md](docs/mcp.md) |
| Installer flags, transactions, doctor/status, bootstrap | [docs/installer.md](docs/installer.md) |
| Supported platform and fixed host tool boundary | [docs/platform.md](docs/platform.md) |
| Installation, prerequisites, helper binaries, clean-HOME checks | [docs/installation.md](docs/installation.md) |
| Installer profiles and selection semantics | [docs/profiles.md](docs/profiles.md) |
| Blood-native vs classic backends and tool requirements | [docs/backends.md](docs/backends.md) |
| Configuration files, environment, paths, and redaction inputs | [docs/configuration.md](docs/configuration.md) |
| Tool approval, ACP permissions, project trust, plugin permissions | [docs/permissions.md](docs/permissions.md) |
| Durable sessions, resume, recovery, and ACP sessions | [docs/sessions.md](docs/sessions.md) |
| Writing, installing, trusting, and calling Blood and TypeScript plugins | [docs/plugin-authoring.md](docs/plugin-authoring.md) |
| Conformance suites, property/fuzz lanes, and integration tests | [docs/conformance-testing.md](docs/conformance-testing.md) |
| Scorecard, startup/tool/benchmark commands, comparative agent benchmarks, and regression gates | [docs/benchmarking.md](docs/benchmarking.md) |
| Security model, review findings, and explicit boundaries | [docs/security.md](docs/security.md) |
| CI matrix, jobs, artifacts, and local reproduction | [docs/ci.md](docs/ci.md) |
| Common errors and recovery steps | [docs/troubleshooting.md](docs/troubleshooting.md) |
| PTY-captured TUI/CLI showcase assets and regeneration | [docs/showcase/README.md](docs/showcase/README.md) |

## Current boundaries

- **Linux x86-64-v3 only.** Other OS/architecture targets are not claimed. Release/helper binaries are static musl full-z builds (pinned musl 1.2.6 sysroot); `harness-manager` and `harness-native` are intentional glibc-dynamic exceptions (`LD_PRELOAD` snapshot-install interposer and search A/B throughput respectively).
- **No Blood TLS/crypto in production.** Transport uses fixed host `/usr/bin/curl`; credential and artifact verification use protected files and external `sha256sum`. See [docs/security.md](docs/security.md).
- **Checksums, not signatures.** Catalog artifacts and the release archive (`release.lock`) are SHA-256 pinned; `bootstrap.sh` downloads only that HTTPS/strict-loopback-pinned archive, verifies it with fixed `/usr/bin/sha256sum` (no environment overrides), rejects absolute/traversal/symlink/hardlink/special archive members, and validates loopback URLs without userinfo. Catalog manifest/artifact network locations remain denied. No signing key or third-party signature verification is claimed.
- **Plugins are trusted user code, not a sandbox.** Installed extensions are hash-verified, environment-scrubbed, immutable per version, and updated only by an explicit `harness extension update` (catalog installer rejects version replacement as `update-rejected`), but `fs.read`/`fs.write`/`process` manifest permissions are declarative. Protocol v3 host actions and dynamic registry callbacks are authorized only for enabled, trusted extensions declaring the exact `action`/`registry` capability, with host-pinned extension identity and bounded workspace-scoped queues/state. `events` emit/poll callbacks require the declared `events` capability; flags, renderers/transformers, components/canvas, and pending namespaces are host-validated and extensions never receive raw terminal handles or in-process TUI objects.
- **RSS and cold-cache claims are scoped.** The scorecard measures warm startup, startup peak RSS, interactive idle RSS, and a clearly labeled file-scoped cold startup (`POSIX_FADV_DONTNEED` on release binaries). A true system-wide cold run requires root to write `/proc/sys/vm/drop_caches`; the harness records the exact skip reason when unprivileged and never labels fresh HOME as cold. The comparative agent benchmark (`bench/compare_agents.py`, opaque external-manifest labels, 11 reps; per-metric interleaving seeds serialized in `orders_meta`, errored/incomplete TUI samples excluded) is warm-cache on this host: metric winners are HarneSSS 5, `reference-a` 1 (version warm 0.187 ms vs HarneSSS 0.189 ms, within 5% fastest set), `reference-b` 1 (binary size), and `reference-c` 0; fastest-set counts are HarneSSS 6, `reference-a` 1, `reference-b` 1, `reference-c` 0. HarneSSS medians: version warm 0.189 ms (p95 0.234), fresh home 0.184 ms, help 0.174 ms, TUI first frame 4.367 ms, input redraw 0.671 ms, idle RSS 4,716 KiB; `reference-b` wins binary size only (HarneSSS 2,007,024 B vs reference-a 18,405,032 B, reference-b 300,897 B, reference-c 123,738,288 B).
- **Contracts:** v1 (release 0.1.0) remains frozen in [docs/contracts.md](docs/contracts.md) and `evidence/phase7/contract-freeze/`; Phase 8 changes are recorded in the v2 draft [docs/contracts-v2.md](docs/contracts-v2.md) and checked by `evidence/phase8/contract-freeze/verify-contracts-v2.py`. Multi-tool turns, retries, usage events, summarizing compaction, thinking levels, print mode, and session metadata are implemented and tracked in [docs/parity.md](docs/parity.md).
- **Live provider validation is manual and scoped.** Phase 7 exercised the OpenAI-compatible adapter against Stencil Cloud (`https://cloud.stencil.so/v1`, `deepseek/deepseek-v4.1-flash`) through fixed host `/usr/bin/curl`: headless ask/tool call/resume, TUI streaming, write approval, quit, and TUI resume. Sanitized evidence is under `evidence/phase7/live-stencil/`; CI remains offline/fixture-based. This is not an external pentest or a claim for other providers/endpoints.
- **External ACP boundary is independently exercisable.** The standalone stdlib-only client `examples/acp_client.py` drives both `harness acp` and direct `harness-acp acp` without TUI internals; the clean-room proof runs it against released binaries.
- **Release archive is pinned but not published by this repository.** `release.lock` records the deterministic archive SHA-256 and GitHub release URL; publishing the tag/asset to GitHub and running the GitHub-hosted workflow are external operator steps.

See [LICENSE](LICENSE) for licensing.
