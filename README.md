# HarneSSS

HarneSSS is a small native coding-agent harness written in [Blood](https://github.com/anomalyco/blood). It provides a R3-style TUI, a scriptable headless `ask`/`resume` interface, an ACP v1 stdio server, and installable plugins/backends behind a thin native core. It is designed for fast startup and a small binary footprint while keeping tool execution, project trust, credentials, and extensions explicit and fail-closed.

This is a Phase 5 pre-release tree. It is **not** a cloud platform, sandbox, or multi-agent system. See [PLAN.md](PLAN.md) for scope and [docs/decisions.md](docs/decisions.md) for the measured decisions and accepted limitations behind every increment.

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

The five binaries above are byte-checked against size ceilings in the release gate (`harness`, `harness-acp` ≤ 2 MiB; `harness-runtime` ≤ 2,162,688 bytes). The manager, native helper, backend adapters, and plugins are built on demand or by the gate; see [docs/installation.md](docs/installation.md).

## Quick start

```sh
# Inspect the recommended installer plan (no writes), then apply it.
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

## Current boundaries

- **Linux x86-64-v3 only.** Other OS/architecture targets are not claimed.
- **No Blood TLS/crypto in production.** Transport uses fixed host `/usr/bin/curl`; credential and artifact verification use protected files and external `sha256sum`. See [docs/security.md](docs/security.md).
- **Checksums, not signatures.** Catalog artifacts are SHA-256 pinned; network bootstrap/downloads remain default-denied.
- **Plugins are trusted user code, not a sandbox.** Installed extensions are hash-verified and environment-scrubbed, but `fs.read`/`fs.write`/`process` manifest permissions are declarative.
- **Interactive idle RSS and cold-page-cache startup are not measured by the current scorecard.** The scorecard reports warm-page-cache startup, startup peak RSS, allocations, copies, and variance with its limitations recorded.
- **Contracts are frozen for v1 (release 0.1.0).** See [docs/contracts.md](docs/contracts.md) and the verified freeze manifest under `evidence/phase5/p5-11-contract-freeze/`.

See [LICENSE](LICENSE) for licensing.
