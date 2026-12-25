# HarneSSS

HarneSSS is a small native coding-agent harness written in [Blood](https://github.com/anomalyco/blood). It provides a full-screen differential TUI with markdown rendering, themes, and interactive pickers, a scriptable headless `ask`/`resume` interface, an ACP v1 stdio server, and installable plugins/backends behind a thin native core. It is designed for fast startup and a small binary footprint while keeping tool execution, project trust, credentials, and extensions explicit and fail-closed.

This is the HarneSSS **0.1.0** release tree (Phase 7). It is **not** a cloud platform, sandbox, or multi-agent system. See [PLAN.md](PLAN.md) for scope, [docs/decisions.md](docs/decisions.md) for the measured decisions and accepted limitations behind every increment, and [evidence/phase7/release-acceptance/README.md](evidence/phase7/release-acceptance/README.md) for the final release gate and acceptance record. Phase 7 adds live Stencil DeepSeek validation and refreshes the Phase 6 release after an OpenAI-compatible usage-chunk fix; Phase 6 evidence remains historical.

## Supported matrix

| Platform | Architecture | Status |
|---|---|---|
| Linux | x86-64-v3 (glibc) | **Supported and tested** (the only CI and release target) |
| macOS | arm64 | Not claimed; planned later |
| Linux | arm64 | Not claimed; planned later |
| Windows | x86-64 | Experimental in Blood, not claimed by HarneSSS |

The CI matrix and release checks cover **Linux x86-64-v3 only**. Do not deploy or claim other platforms until they are built and tested there.

## Build from source

Prerequisites: Blood `0.0.23` with its matching std-store, Clang 16+, Python 3, and Linux x86-64-v3. The lockfile `package.lock` pins all Blood source dependencies; see [docs/installation.md](docs/installation.md) for the full setup, pinned CI install, and helper-binary builds.

```sh
blood check
blood test --timeout 20
blood build --lto thin --opt 3 harness.app.main -o harness
blood build --lto thin --opt 3 harness.runtime.main -o harness-runtime
blood build --lto thin --opt 3 harness.manager.main -o harness-manager
blood build --lto thin --opt 3 harness.acp.main -o harness-acp
blood build --lto thin --opt 3 harness.native.main -o harness-native
```

The five binaries above are byte-checked against size ceilings in the release gate (`harness`, `harness-acp` ≤ 2 MiB; `harness-runtime` ≤ 2,818,048 bytes, the Phase 6 measured re-baseline). The manager, native helper, backend adapters, and plugins are built on demand or by the gate; see [docs/installation.md](docs/installation.md).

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
./harness tui
```

Profiles, backend choices, provider configuration, permissions, sessions, plugins, testing, benchmarks, security, and troubleshooting are documented under [docs/](#documentation).

## Documentation

| Topic | Document |
|---|---|
| Frozen v1 contracts (core, TUI, config, session, extension, CLI, ACP) | [docs/contracts.md](docs/contracts.md) |
| Installation, prerequisites, helper binaries, clean-HOME checks | [docs/installation.md](docs/installation.md) |
| Installer profiles and selection semantics | [docs/profiles.md](docs/profiles.md) |
| Blood-native vs classic backends and tool requirements | [docs/backends.md](docs/backends.md) |
| Configuration files, environment, paths, and redaction inputs | [docs/configuration.md](docs/configuration.md) |
| Tool approval, ACP permissions, project trust, plugin permissions | [docs/permissions.md](docs/permissions.md) |
| Durable sessions, resume, recovery, and ACP sessions | [docs/sessions.md](docs/sessions.md) |
| Writing, installing, trusting, and calling Blood plugins | [docs/plugin-authoring.md](docs/plugin-authoring.md) |
| Conformance suites, property/fuzz lanes, and integration tests | [docs/conformance-testing.md](docs/conformance-testing.md) |
| Scorecard, startup/tool/benchmark commands, and regression gates | [docs/benchmarking.md](docs/benchmarking.md) |
| Security model, review findings, and explicit boundaries | [docs/security.md](docs/security.md) |
| CI matrix, jobs, artifacts, and local reproduction | [docs/ci.md](docs/ci.md) |
| Common errors and recovery steps | [docs/troubleshooting.md](docs/troubleshooting.md) |
| PTY-captured TUI/CLI showcase assets and regeneration | [docs/showcase/README.md](docs/showcase/README.md) |

## Current boundaries

- **Linux x86-64-v3 only.** Other OS/architecture targets are not claimed.
- **No Blood TLS/crypto in production.** Transport uses fixed host `/usr/bin/curl`; credential and artifact verification use protected files and external `sha256sum`. See [docs/security.md](docs/security.md).
- **Checksums, not signatures.** Catalog artifacts and the release archive (`release.lock`) are SHA-256 pinned; `bootstrap.sh` downloads only that HTTPS/strict-loopback-pinned archive, verifies it with fixed `/usr/bin/sha256sum` (no environment overrides), rejects absolute/traversal/symlink/hardlink/special archive members, and validates loopback URLs without userinfo. Catalog manifest/artifact network locations remain denied. No signing key or third-party signature verification is claimed.
- **Plugins are trusted user code, not a sandbox.** Installed extensions are hash-verified, environment-scrubbed, immutable per version, and updated only by an explicit `harness extension update` (catalog installer rejects version replacement as `update-rejected`), but `fs.read`/`fs.write`/`process` manifest permissions are declarative.
- **RSS and cold-cache claims are scoped.** The scorecard measures warm startup, startup peak RSS, interactive idle RSS, and a clearly labeled file-scoped cold startup (`POSIX_FADV_DONTNEED` on release binaries). A true system-wide cold run requires root to write `/proc/sys/vm/drop_caches`; the harness records the exact skip reason when unprivileged and never labels fresh HOME as cold.
- **Contracts are frozen for v1 (release 0.1.0).** See [docs/contracts.md](docs/contracts.md) and the verified Phase 7 freeze manifest under `evidence/phase7/contract-freeze/`.
- **Live provider validation is manual and scoped.** Phase 7 exercised the OpenAI-compatible adapter against Stencil Cloud (`https://cloud.stencil.so/v1`, `deepseek/deepseek-v4.1-flash`) through fixed host `/usr/bin/curl`: headless ask/tool call/resume, TUI streaming, write approval, quit, and TUI resume. Sanitized evidence is under `evidence/phase7/live-stencil/`; CI remains offline/fixture-based. This is not an external pentest or a claim for other providers/endpoints.
- **External ACP boundary is independently exercisable.** The standalone stdlib-only client `examples/acp_client.py` drives both `harness acp` and direct `harness-acp acp` without TUI internals; the clean-room proof runs it against released binaries.
- **Release archive is pinned but not published by this repository.** `release.lock` records the deterministic archive SHA-256 and GitHub release URL; publishing the tag/asset to GitHub and running the GitHub-hosted workflow are external operator steps.

See [LICENSE](LICENSE) for licensing.
