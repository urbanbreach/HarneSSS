# HarneSSS

HarneSSS is a small native coding-agent harness written in [Blood](https://github.com/anomalyco/blood). It provides a full-screen differential TUI with markdown rendering, themes, and interactive pickers, a scriptable headless `ask`/`resume` interface, an ACP v1 stdio server, and installable plugins/backends behind a thin native core. It is designed for fast startup and a small binary footprint while keeping tool execution, project trust, credentials, and extensions explicit and fail-closed.

This tree contains the HarneSSS **0.1.0** release baseline (Phase 7) plus parity work through Phases 8–17 and the final extras increment: multi-tool/retry/usage/compaction/session/headless updates, provider catalog and auth CLI, Blood tool schemas, extension API v3 with host actions, dynamic registry (including flags, pending Code Mode namespaces, and entry/markdown/component renderers), inter-extension events, host-mediated canvas/component/overlay UI, authoring CLI, TypeScript/Node and Python SDKs, RPC mode, the Psychoscript Code Mode helper, the MCP client foundation, the Linux kernel command sandbox (Landlock+seccomp), cooperative `harness each`/`harness race` fleets, and `task` subagents. It is **not** a cloud platform or a general VM/container boundary: its command sandbox fences model shell commands on Linux x86-64 and fails closed, while extensions remain trusted user executables rather than OS-sandboxed. See [PLAN.md](PLAN.md) for scope, [docs/decisions.md](docs/decisions.md) for measured decisions and accepted limitations, and [evidence/phase7/release-acceptance/README.md](evidence/phase7/release-acceptance/README.md) for the 0.1.0 release gate. Feature status is tracked in [docs/parity.md](docs/parity.md) and [docs/parity.json](docs/parity.json), with phase evidence under [evidence/](evidence/) and additive contract changes in [docs/contracts-v2.md](docs/contracts-v2.md).

Recent extension-system work extends this surface with API v1–3 manifest
discovery/trust/reload and conventional package directories, full tool
metadata/exposure/orchestration (namespaces, annotations, output schemas,
deferred search, built-in overrides, `prepare_arguments`, structured results),
bounded host context callbacks and a 30-operation action queue with `wait_ms`
completion, expanded hook payloads/direct decisions with 2 s/10 s dispatch
bounds, UI bridge operations (themes, editor component, autocomplete, terminal
input, custom overlays, dialog `timeout_ms`/`blocked_kind`), full TypeScript and
Python SDK coverage, Blood `AgentSessionRuntime`/resource-loader extensions, and
richer Code Mode catalogs, console/output markers, nested call IDs, usage
aggregation, model helpers, and `codemode.mode`/`inlineBudget` settings.

## Supported matrix

| Platform | Architecture | Status |
|---|---|---|
| Linux | x86-64-v3 (glibc) | **Supported and tested** (the only CI and release target); release/helper binaries are static musl except the glibc-dynamic manager |
| macOS | arm64 | Not claimed; planned later |
| Linux | arm64 | Not claimed; planned later |
| Windows | x86-64 | Experimental in Blood, not claimed by HarneSSS |

The CI matrix and release checks cover **Linux x86-64-v3 only**. Do not deploy or claim other platforms until they are built and tested there.

## Build from source

Prerequisites: Blood `0.0.28` with its matching std-store, Clang 16+, `make`/a C compiler, Python 3, and Linux x86-64-v3. The lockfile `package.lock` pins all Blood source dependencies; see [docs/installation.md](docs/installation.md) for the full setup, pinned CI install, and helper-binary builds. Static release builds fetch/build a pinned musl `1.2.6` sysroot with `sh scripts/fetch_musl_sysroot.sh` and export `BLOOD_MUSL_SYSROOT`:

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

The release gate enforces size ceilings for `harness` (≤ 2,883,584 bytes), `harness-acp` (≤ 3,670,016 bytes), and `harness-runtime` (≤ 6,815,744 bytes); `harness-manager` and `harness-native` (both glibc dynamic) are recorded but uncapped (see `docs/decisions.md` for the measured re-baseline). Final measured sizes are `harness` 2,814,856 B (sha256 `fbd527e3…`), `harness-runtime` 6,621,128 B (`5031f249…`), `harness-acp` 3,540,520 B (`19676cc1…`), `harness-manager` 4,560,616 B (`b67df680…`, glibc dynamic), and `harness-native` 3,450,856 B (`764f66ee…`, glibc dynamic, uncapped). All entries except `harness-manager` and `harness-native` are static musl full-z builds; `harness-manager` is intentionally glibc dynamic so `tests/extension_integration.py`'s `LD_PRELOAD` swap interposer can verify snapshot installation, and `harness-native` stays glibc dynamic because the static-musl build regressed search throughput beyond the A/B gate budget. Optional helpers are built separately (static musl by the gate):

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

# Cooperative fleets (sandbox on by default); each reads work items from stdin.
printf 'src/a.blood\nsrc/b.blood\n' | ./harness each --check 'test -f {}' 'Review {}'
./harness race -n 3 --check 'make test' 'Fix the failing test'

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
| CLI commands, ask/resume sandbox flags, `each`/`race` fleets, `task` subagents, JSONL modes, RPC, export | [docs/cli.md](docs/cli.md) |
| TUI commands, themes, keybindings, and current parity gaps | [docs/tui.md](docs/tui.md) |
| Blood tools (`bread`..`bweb`) and optional classic adapters | [docs/blood-tools.md](docs/blood-tools.md) |
| Extension protocol v1/v2/v3 (host context/actions, registry, flags, events, tool metadata, hooks, renderers/canvas, UI bridge, rich UI), CLI, trust, and surface integration | [docs/extensions.md](docs/extensions.md) |
| Packages, conventional/reference discovery, filters, metadata/changelogs, reconciliation helpers | [docs/packages.md](docs/packages.md) |
| Skills (ancestor/standalone/lenient frontmatter), prompts, context records, themes (light/dark pairs/system palette) | [docs/content.md](docs/content.md) |
| Psychoscript Code Mode helper, catalogs/namespaces, console/output contract, pending namespaces, model helpers, limits | [docs/codemode.md](docs/codemode.md) |
| MCP configuration, transports, CLI, and boundaries | [docs/mcp.md](docs/mcp.md) |
| Installer flags, transactions, doctor/status, bootstrap | [docs/installer.md](docs/installer.md) |
| Supported platform and fixed host tool boundary | [docs/platform.md](docs/platform.md) |
| Installation, prerequisites, helper binaries, clean-HOME checks | [docs/installation.md](docs/installation.md) |
| Installer profiles and selection semantics | [docs/profiles.md](docs/profiles.md) |
| Blood-native vs classic backends and tool requirements | [docs/backends.md](docs/backends.md) |
| Configuration files, environment, paths, and redaction inputs | [docs/configuration.md](docs/configuration.md) |
| Tool approval, command sandbox levels/placement, ACP permissions, project trust, plugin permissions | [docs/permissions.md](docs/permissions.md) |
| Durable sessions, resume, recovery, and ACP sessions | [docs/sessions.md](docs/sessions.md) |
| Writing, installing, trusting, and calling Blood and TypeScript plugins | [docs/plugin-authoring.md](docs/plugin-authoring.md) |
| Conformance suites, property/fuzz lanes, and integration tests | [docs/conformance-testing.md](docs/conformance-testing.md) |
| Scorecard, startup/tool/benchmark commands, comparative agent benchmarks, and regression gates | [docs/benchmarking.md](docs/benchmarking.md) |
| Security model, kernel command sandbox design/limitations, review findings, and explicit boundaries | [docs/security.md](docs/security.md) |
| CI matrix, jobs, artifacts, and local reproduction | [docs/ci.md](docs/ci.md) |
| Common errors and recovery steps | [docs/troubleshooting.md](docs/troubleshooting.md) |
| PTY-captured TUI/CLI showcase assets and regeneration | [docs/showcase/README.md](docs/showcase/README.md) |

## Current boundaries

- **Linux x86-64-v3 only.** Other OS/architecture targets are not claimed. Release/helper binaries are static musl full-z builds (pinned musl 1.2.6 sysroot); `harness-manager` and `harness-native` are intentional glibc-dynamic exceptions (`LD_PRELOAD` snapshot-install interposer and search A/B throughput respectively).
- **Transport and TLS.** Provider transport uses an in-process pure-Blood loopback HTTP client for exact loopback plain-HTTP (`127.0.0.1`, `localhost`, `[::1]`); HTTPS, non-loopback, cloud, signing, extra-header, and extension streams fall back to fixed host `/usr/bin/curl`. Header file secrets remain `0600` and absent from child argv/env. Credential and artifact verification use protected files and external `sha256sum`; no Blood TLS/crypto is used in production. See [docs/security.md](docs/security.md).
- **Checksums and attestations.** Catalog artifacts and the release archive (`release.lock`) are SHA-256 pinned; `bootstrap.sh` downloads only that HTTPS/strict-loopback-pinned archive, verifies it with fixed `/usr/bin/sha256sum` (no environment overrides), rejects absolute/traversal/symlink/hardlink/special archive members, and validates loopback URLs without userinfo. Release assets published by the release workflow on a tag ref carry an `actions/attest-build-provenance` attestation; extension manifests may additionally carry publisher RSA/SHA-256 signatures verified against user-trusted keys. Catalog manifest/artifact network locations remain denied.
- **Command sandbox, fleets, and subagents.** Model shell commands are fenced on Linux x86-64 by Landlock + seccomp (levels `on`/`offline`/`off`, default `on`, Work/Strict profiles; fail-closed when the fence is unavailable). Workspace writes are allowed in Work mode; Strict is read-only/temp-only with no sockets; Offline blocks IP sockets while allowing local Unix sockets; `outside: true` requires explicit approval. The shell command fence applies only to the shell/spawned command path: host file tools, capability adapters, provider/MCP traffic, and MCP/extension tools are outside that profile; extension sidecars use their own permission-derived Landlock+seccomp fence (`fs.read`/`fs.write`/`network` enforced, `process` declarative, fail closed when unavailable). `harness each`/`harness race`, TUI `/race [N] CHECK -- PROMPT`, RPC `fleet` (`fleet_start`/`fleet_result` events), the ACP custom method `harness/fleet`, and `task` subagents drive workers cooperatively through `Agent.poll` and do not dispatch synchronous extension hooks; single-agent `ask`/`tui`/`rpc`/`acp` keep bounded synchronous hook behavior. `task` runs at most 8 subagents (6 concurrent) with read-only defaults, 60 tool results, a 10-minute limit, 8 KiB reports, no nesting, and auto-denied approval prompts; fleet/race apply the active permission mode. See [docs/security.md](docs/security.md) and [docs/permissions.md](docs/permissions.md).
- **Plugins are fenced and optionally signed user code.** Installed extensions are hash-verified, environment-scrubbed, immutable per version, and updated only by an explicit `harness extension update` (catalog installer rejects version replacement as `update-rejected`). Sidecars run under a permission-derived Landlock+seccomp fence (`fs.read`/`fs.write`/`network` enforced, `process` declarative, fail closed when unavailable); manifests may carry publisher RSA/SHA-256 signatures requiring `--trust-publisher` and a mode-0600 trusted key, while unsigned manifests keep SHA-256 integrity only. Protocol v3 host actions and dynamic registry callbacks are authorized only for enabled, trusted extensions declaring the exact `action`/`registry` capability, with host-pinned extension identity and bounded workspace-scoped queues/state. `events` emit/poll callbacks require the declared `events` capability; flags, renderers/transformers, components/canvas, and pending namespaces are host-validated and extensions never receive raw terminal handles or in-process TUI objects.
- **RSS and cold-cache claims are scoped.** The scorecard measures warm startup, startup peak RSS, interactive idle RSS, and a clearly labeled file-scoped cold startup (`POSIX_FADV_DONTNEED` on release binaries). A true system-wide cold run requires root to write `/proc/sys/vm/drop_caches`; the harness records the exact skip reason when unprivileged and never labels fresh HOME as cold. The recorded pre-0.0.28 15-rep reference comparison (`bench/compare_reference.py`, warm cache, CPU-pinned; JSON in `evidence/benchmarks/reference-vs-harness.json`) measured HarneSSS 2,059,016 B versus reference 300,897 B (binary size loss), version warm 0.139 vs 4.848 ms, help 0.130 vs 4.804 ms, fresh HOME 0.132 vs 4.948 ms, TUI first frame 7.412 vs 12.159 ms, TUI idle RSS 5,008 vs 3,116 KiB (loss), agent turn 4.129 vs 11.165 ms, 8-item fleet 11.402 vs 47.151 ms (peak RSS 4,608 vs 9,724 KiB), sandboxed shell 10.143 vs 19.617 ms, and startup peak RSS 1,692 vs 2,568 KiB. Earlier 11-rep `agents-final.json` scorecard outcomes are historical and superseded.
- **Contracts:** v1 (release 0.1.0) remains frozen in [docs/contracts.md](docs/contracts.md) and `evidence/phase7/contract-freeze/`; Phase 8 changes are recorded in the v2 draft [docs/contracts-v2.md](docs/contracts-v2.md) and checked by `evidence/phase8/contract-freeze/verify-contracts-v2.py`. Multi-tool turns, retries, usage events, summarizing compaction, thinking levels, print mode, and session metadata are implemented and tracked in [docs/parity.md](docs/parity.md).
- **Live provider validation is scoped and repeatable.** Phase 7 exercised the OpenAI-compatible adapter against Stencil Cloud (`https://cloud.stencil.so/v1`, `deepseek/deepseek-v4.1-flash`); `tests/provider_live_smoke.py` provides the deterministic loopback smoke and an optional gated Stencil live smoke (`evidence/phase17/live-provider-smoke.json`). Native Anthropic/Responses/Google/Vertex/Bedrock and the rest of the catalog remain loopback/fixture-tested; CI stays offline/fixture-based. This is not an external pentest or a live-conformance claim for other providers/endpoints.
- **External ACP boundary is independently exercisable.** The standalone stdlib-only client `examples/acp_client.py` drives both `harness acp` and direct `harness-acp acp` without TUI internals; the clean-room proof runs it against released binaries.
- **Release archive is pinned and published.** `release.lock` records the deterministic archive SHA-256 and GitHub release URL (`https://github.com/urbanbreach/HarneSSS/releases/tag/v0.1.0`); the release workflow can re-publish the same pinned assets on a tag ref.

See [LICENSE](LICENSE) for licensing.

<!-- release-metrics:start -->
**Release metrics** (generated by `scripts/regen_release_metrics.py`; do not edit):

- Release: `0.1.0` (`stable`, `linux-x86_64-v3`); archive `harness-0.1.0-linux-x86_64-v3.tar.gz` — 19,742,693 bytes, SHA-256 `57f3cc10b831c2b0d9e1efb5ac9f6b71d5ebf4134ab208bacb6749726e8d5681`; `release.lock` SHA-256 `63ffb3085dc06b4c1c6364a8992fc059b42958114ecba6bb6db339dce7d9144f`
- Caps: `harness` ≤ 2,883,584 B, `harness-acp` ≤ 3,670,016 B, `harness-runtime` ≤ 6,815,744 B, LOC ≤ 200,000 code lines
- Binaries: `harness` 2,814,856 B (`fbd527e3df9557c5b92bd5fbecff275ae46a926974eed68017f8bfdb5ab14f73`), `harness-runtime` 6,621,128 B (`5031f249747410a21e845fd881edc03f958656ed978096cdf15b23e195eff5e8`), `harness-acp` 3,540,520 B (`19676cc1819766526114330dca2c4f1b77dea6ebec18d2207d918b8098e18dd3`), `harness-manager` 4,560,616 B (`b67df6807d4bf8497f6d2b4eb53ec3a1ce4672defaaa9d1c20a00dfebe6ab9d2`), `harness-native` 3,450,856 B (`764f66ee52e563615bee7566fefce816c73aa509a70e5a35e98ba82de297c079`)
- LOC: 193,848 code lines across 484 files (production 133,364, tests 60,484; Blood 146,967, Python 44,744, Shell 1,175, C 962); LOC ceiling 200,000 code lines
- Gate: 96/96 records passed; debug tests 1,242/1,242 (875 executed, 367 cached); release tests 1,233/1,233; lint rc 0, 8,447 visible advisories
- Checks: reproducibility 310; bootstrap integration 74; parity 139 rows (132 complete, 7 external); closure audit 20 checks/0 failures; platform matrix 32
<!-- release-metrics:end -->
