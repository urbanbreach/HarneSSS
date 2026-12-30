# HarneSSS implementation plan

This plan continues from the completed **0.1.0 / Phase 7** baseline. The target is now
feature-for-feature parity with the reference coding-agent feature surface, implemented
natively in Blood, with lean composition, strong performance, and HarneSSS's own product
identity. Phases 0–7 remain the historical implementation record in git history,
`docs/decisions.md`, and `evidence/phase0`–`evidence/phase7`; their Code Mode and MCP scope
exclusions are superseded here.

## Product target

- **Functional parity, Blood-native.** Every row in the versioned parity manifest must be
  available in HarneSSS with equivalent user-visible behavior: commands, defaults, options,
  state transitions, edge cases, error semantics, and visible output. Internal formats may
  differ where import/export or migration is provided.
- **Parity manifest is the contract.** `docs/parity.md` plus a machine-readable companion
  (for example `docs/parity.json`) define the pinned parity baseline by digest and date.
  Each row records feature ID, phase, owning component, contract version, tests, benchmark,
  and status. A phase is not complete while one of its rows is partial.
- **Reference-neutral naming.** No other harness, agent, or product names appear in source,
  identifiers, comments, fixtures, tests, documentation, or commit messages. Use neutral
  terms such as `reference`, `parity target`, and `parity row`; provider/model/protocol
  identifiers required for interoperability remain allowed. `Psychoscript` is an allowed
  language-runtime dependency name.
- **Composition over a monolith.** The minimal core stays small and fast. Optional features
  and tools ship as first-party Blood plugins/helpers and are selected by the installer;
  disabled components add no startup time, RSS, and no model-visible tools or TUI commands.
- **1:1 TUI with HarneSSS branding.** Match the reference TUI's layout, component
  hierarchy, density, color roles, states, dialogs, pickers, and key behavior 1:1, while
  using HarneSSS's own wordmark, product strings, help/version text, and owned visual
  identity. Do not copy third-party logos, artwork, or prose.
- **Performance and leanness are gates.** Every phase measures startup, RSS, frame/input
  latency where relevant, tool/plugin dispatch, session resume, provider streaming, binary
  size, and source size on the same host. Hot paths avoid allocations/copies; optional
  components are lazily loaded or separate executables; no feature lands without a budget
  and verified output.
- **Safety remains additive.** Keep the single permission path, fail-closed validation,
  protected credentials, redaction, project trust, checksum-pinned immutable artifacts,
  crash-safe recovery, and explicit non-sandbox disclosure. Strict approvals remain the
  default even where the reference default is more permissive; permissive modes are explicit
  opt-ins.
- **All providers are native.** Every provider, authentication flow, subscription method,
  model family, local-model path, custom-endpoint mode, and model capability present in the
  parity baseline is implemented natively in Blood—no delegation to an external agent.
- **All capabilities are in scope.** This includes Code Mode through pure-Blood
  Psychoscript, a first-party MCP client, a feature-equivalent Blood extension system,
  packages/content discovery, complete CLI/JSON/RPC/embedding surfaces, and cross-platform
  distribution.
- **Out of scope.** No GUI, cloud platform, payments, multi-tenant service, remote
  execution, or core sub-agents/plan mode (the reference core ships without the latter two
  as well; they may only be offered later as extensions). No bit-for-bit compatibility
  with another harness's config, session, or extension files beyond defined import/export
  adapters.

## Phase map

| Phase | Theme | Primary parity areas |
|---|---|---|
| 8 | Core loop, compaction, sessions, headless basics | Multi-tool turns, retry, usage/cost, summarization, session tree, print/JSON CLI |
| 9 | Providers, auth, models, multimodal | All provider protocols/catalog, OAuth/subscriptions, images, local models, thinking levels |
| 10 | Blood extension system v2, packages, content | Tools/commands/UI/hooks/providers via extensions, packages, lazy skills, prompts, context files |
| 11 | Blood tool suite and installer composition | `bgrep`/`bfind`/`bjson`/`bpick`/`bdiff`/`bweb`, interactive feature/tool installer |
| 12 | Automation and embedding surfaces | Full CLI, JSON events, RPC JSONL, Blood SDK, ACP v2, share/update commands |
| 13 | Code Mode on Psychoscript | Confined tool-scripting VM, tool namespaces, limits, suspend/resume, MCP/extension integration |
| 14 | MCP client | stdio/HTTP transports, exposure modes, resources/prompts, OAuth, manager UI |
| 15 | TUI parity and HarneSSS branding | 1:1 layout/interaction/states, keybindings, pickers, extension UI, image/mouse support |
| 16 | Cross-platform, distribution, update | Linux/arm64, macOS, Windows, Termux; installers, packages, self-update, release matrix |
| 17 | Parity closure, hardening, release | Full manifest closure, performance/security review, contracts v2 freeze, first public release (0.1.0) |

## Completed baseline and invariants to preserve

The 0.1.0 release tree (Phase 7) provides the foundation: one agent core shared by TUI,
headless `ask --json`/`resume`, and ACP v1; strict permission/trust/redaction handling;
framed crash-safe sessions; native/classic tool backends with verified-identical output;
immutable checksum-pinned plugins/content; differential virtualized TUI; and an extensive
reproducible gate/scorecard record under `evidence/phase7/`.

Baseline bar to keep or improve: `harness` **0.336 ms** version median and **2,660 KiB**
startup peak RSS, interactive idle TUI RSS **5,428 KiB**, five core binaries at
**9,529,664 bytes**, release archive **8,154,543 bytes**, **58,062** code lines / 232 files,
and **60/60** gate records. The Phase 6/7 LOC ceiling (60,000) and binary caps apply to that
baseline; parity work must measure and record per-component caps instead of silently growing
the core, and any change to the existing caps requires a measured decision like Phase 6's
re-baseline.

Non-negotiable invariants:

- ACP v1 remains functional throughout; breaking client-visible changes require a versioned
  contract and migration notes.
- Every model-originated file write, shell command, network action, and capability call
  passes the shared permission path. Headless actions still require `--yes` or fail closed.
- Provider secrets never enter argv, logs, session records, error text, or TUI output;
  credential stores stay mode 0600 in 0700 directories; redaction applies at every egress.
- Artifacts (release, catalog, plugins, packages) stay SHA-256 pinned and immutable per
  version; project-origin resources require explicit trust; checksums are not signatures.
- Recovery semantics stay fail-closed: uncertain side effects are recorded, never replayed.
- The differential TUI renderer and hot-path budgets stay in place; new features are lazy,
  off the startup path, or separate helper binaries where measurements require it.
- The parity work fixes the current plan/implementation mismatch: selected skill bodies are
  injected in full at startup today, while lazy metadata/on-demand loading is required in
  Phase 10.

## Component composition

| Component | Form | Responsibility |
|---|---|---|
| `harness` / `harness-runtime` / `harness-manager` / `harness-acp` | Core binaries (sizes re-baselined by measured decision) | Launcher/routes, agent loop, TUI, config/trust/permissions, session store, provider engine, content/skill/prompt loader, extension host, package manager, ACP |
| `harness-native` + `bgrep`, `bfind`, `bjson`, `bpick`, `bdiff`, `bweb` | First-party Blood tool helpers/plugins | Tool equivalents with canonical schemas/output; selected by installer; classic adapters optional |
| `harness-codemode` | First-party Blood helper/plugin linking the pure-Blood Psychoscript packages | Confined scripting VM, tool/model bridge, snapshots, limits; no FFI, no external JS runtime |
| `harness-mcp` | First-party Blood helper/plugin built on the extension/host bridge | MCP transports, protocol negotiation, OAuth, exposure, resources/prompts |
| `bimg`, `bllama` (names provisional) | First-party optional Blood helpers | Image decode/resize/codec; local GGUF model router integration |
| Provider catalog | Pinned data + native code in provider engine | All providers, auth definitions, model metadata, pricing/context/capabilities |
| Blood extensions/packages | Sidecar binaries + content packages | Third-party tools, commands, hooks, providers, UI, skills, prompts, themes |
| Classic adapters | Optional adapters only | Existing external tool compatibility; never the default for parity |

Official heavy components may be dedicated helpers and use the stable extension protocol
where it meets performance budgets. Performance-critical seams may use an internal Blood
interface with the same contracts, but never an external JS runtime or FFI. Third-party
extensions always use the stable, versioned plugin protocol.

## Phase 8 — Core loop, compaction, sessions, and headless basics

### End product

- **Parity manifest and contract v2 scaffolding.** Create `docs/parity.md` plus the
  machine-readable manifest; define v2 contracts for core events/messages/tools, sessions,
  CLI, and ACP while keeping the v1 0.1.0 contracts in a compatibility section. Record
  migrations and freeze records per phase.
- **Multi-tool agent turns.** Accept one or more tool calls per assistant turn (including
  stream-interleaved indexes), execute independent calls in parallel with deterministic
  result ordering, route all calls through the single permission path, cancel individually
  or as a group, and never fail a turn merely because it contains multiple tool calls.
- **Retries and queues.** Automatic retry of transient provider failures with bounded
  attempts, backoff/jitter, and visible retry events; retry classification excludes already
  uncertain side effects. Add steering and follow-up queue modes (`all` and
  `one-at-a-time`), preserving Enter-vs-Alt-Enter semantics, abort-to-editor restoration,
  and queue visibility.
- **Context, usage, cost.** Parse provider usage data when present; track input, output,
  cache-read/cache-write tokens and cost per turn/session; fall back to marked approximate
  counters only when the provider omits usage. Remove the hard-coded 128k window and drive
  status/footer/compaction from the active model's catalog metadata (completed in Phase 9).
- **Summarizing compaction.** Replace marker-only truncation with LLM-generated structured
  summaries: configurable reserve/keep thresholds, iterative summary carry-over, manual
  `/compact [instructions]`, automatic threshold trigger, one compact-and-retry overflow
  recovery, active-tool-pair safety, and branch summaries. Durable history stays complete;
  redaction runs before summaries; summarization retries/events are surfaced. Keep bounded
  middle-truncation of large tool outputs with a marker and full payload in a session side
  file or temp file path.
- **Thinking/reasoning data.** Carry model thinking level and budget metadata through the
  message/event/session model and wire request builders (provider mapping lands in Phase 9);
  keep streamed reasoning display-only and redacted.
- **Session format v2 (tree semantics).** Extend the framed log/snapshot format with
  parent/leaf tree entries while retaining CRC32C accident checks, snapshot + tail resume,
  side payloads, exclusive/shared locks, and fail-closed recovery. Support branch navigation
  and editing to create branches, fork/clone, branch summaries, session metadata (cwd,
  model, thinking), picker search/rename/delete/sort/filter, cwd-bound resume rules, and
  v1→v2 migration. Export JSONL and HTML; preserve the full record.
- **Session CLI flags.** Add `--continue`, `--resume` picker, `--session <path|id>`,
  `--session-id`, `--fork`, `--session-dir`, `--no-session`, and `--name`, with reference
  cwd/resume semantics.
- **Headless basics.** Add plain final-text print mode with piped stdin/stdout detection,
  `@file` text attachments, and the full JSONL event schema for message/thinking/tool/
  usage/retry/compaction/queue/session events. Keep existing `ask --json` v1 behavior
  behind its versioned contract.
- **Error and truncation semantics.** Match reference behavior for partial JSON, stream
  cutoff, length stops, tool-result truncation markers, aborted runs, and exit classes.

### Tests

- Streaming parser fixtures for parallel/multiple tool calls, split boundaries, malformed
  arguments, cancellation during execution, partial tool failures, and deterministic result
  ordering.
- Retry classification/backoff/max-attempt tests, abort-during-retry, and no-retry-on-
  uncertain-side-effect tests.
- Usage/cost/context tests across providers with missing, partial, cache, and null usage
  values; footer/compaction tests using model metadata windows.
- Compaction tests: threshold triggers, iterative summaries, manual instructions, overflow
  recovery, tool-pair preservation, summary failure, branch summaries, redaction, and full
  history retention.
- Session tree property/fuzz tests: arbitrary truncation, CRC corruption, snapshot/tail
  equivalence, branch edits/leaves, v1 migration, side-file bounds, fork/clone isolation,
  JSONL/HTML round-trip, and concurrent-writer limits.
- CLI golden tests for print mode, piped stdin, `@file`, session flags, exit codes, isolated
  stdout/stderr, and schema-stable JSONL events.
- Performance: parallel tool dispatch, summary latency, session append/resume on small and
  large fixtures, and startup/RSS regression gates.

### Verification

- Run `blood check`, `blood lint`, `blood test`, `blood test --release`; build debug and
  optimized binaries and exercise both TUI and headless paths through PTYs/fixtures.
- Extend the existing gate records; run the scorecard and compare against Phase 7 budgets;
  write `evidence/phase8/` and append measured decisions to `docs/decisions.md`.
- Close every Phase 8 parity row with tests and evidence before starting Phase 9.

## Phase 9 — Providers, authentication, model catalog, and multimodal capability

### End product

- **Provider catalog data.** Pinned, versioned JSON catalog covering every provider,
  authentication mode, subscription flow, model, alias, context/output limit, pricing,
  input modality, tool-call dialect, reasoning/thinking capability/budget, cache behavior,
  and image/decision-model type in the parity baseline. Load lazily, cache offline, refresh
  through an explicit update path, and generate a coverage report proving every parity row
  maps to an adapter and a fixture.
- **Native Blood provider adapters.** Implement all wire protocols in the catalog natively:
  Chat Completions-compatible, Responses-style, Messages-style, Google generative/Vertex,
  AWS Bedrock Converse, plus custom endpoint protocols. Normalize streaming text/tool/
  thinking/usage events, multi-tool calls, images, cached tokens, finish reasons, retries,
  timeouts, cancellation, and provider errors with bounded SSE/turn reads.
- **Authentication engine.** Protected credential store (atomic, 0600/0700), API keys from
  config/env/secret commands, OAuth/device/login flows with PKCE and redirect-URL paste,
  token refresh and revocation, subscription account selection, ambient cloud credentials
  and workload-identity flows, per-provider environment variable precedence, multiple
  accounts, and `auth login|logout|check|print-*` commands consistent with the reference
  surface. Support custom endpoints/models with env/command interpolation and overrides.
- **Crypto/TLS decision gate.** Implement or bind every required primitive (randomness,
  SHA-256, HMAC, base64url, PKCE challenge, token/JWT signing and verification subsets)
  through audited Blood implementations or a minimal audited helper with published test
  vectors; no unaudited cryptography in production. Keep fixed-host `curl` transport unless
  a Blood TLS implementation becomes audited and approved. Record the decision and threat
  model before provider auth ships.
- **Model selection and capabilities.** Model picker/search, provider/model/thinking flags,
  wildcard/scoped model cycling, aliases, thinking level/budget mapping and clamping,
  vision capability checks, model metadata display, real token/cost accounting, context
  window tracking, and router/virtual-model support for extensions and built-ins.
- **Multimodal support.** Content blocks for text and images across messages, sessions,
  JSON/RPC/ACP, and provider requests; `@file` image loading, clipboard/paste/drag images,
  MIME detection, optional resize/compression through the `bimg` helper, image results in
  tools/MCP, and generated image/decision model APIs exposed to Code Mode in Phase 13.
- **Local models.** Integration with a llama.cpp-compatible local router as a first-party
  optional component: discover/load/unload/select models, model metadata, and normal model
  selection/cycling behavior.
- **Provider extension seam.** The Phase 10 extension API can register providers, models,
  auth flows, and streaming handlers through the plugin protocol; built-in providers remain
  native Blood code.

### Tests

- Per-provider adapter conformance fixtures: split SSE/chunks, tool-call arrays, malformed
  data, cancellation, timeout, context overflow/length stop, usage/cache tokens, reasoning
  deltas, image content blocks, error taxonomy, and header/auth injection.
- Catalog coverage: every parity provider/model row has adapter, metadata, auth, and fixture
  references; unknown provider/model fail closed with actionable diagnostics.
- Auth security tests: PKCE/token refresh, credential file modes/symlinks, no secrets in
  argv/logs/sessions/screenshots, concurrent refresh, expired/revoked tokens, multi-account
  isolation, env/config/command precedence, custom endpoint URL validation, and
  project-config secret restrictions.
- Cryptographic test vectors for every new primitive; failure paths fail closed.
- Multimodal round trips for text+image input, image tool results, resize paths, unsupported
  model rejection, and redaction.
- Provider streaming overhead, startup/memory impact, and firmware/local-model failure
  paths.

### Verification

- Run offline provider fixtures for every adapter and model row in CI; run a documented
  live matrix for representative providers/auth modes with sanitized evidence and no
  credentials in artifacts.
- Re-run the scorecard and provider/client latency benchmarks; record component binary/RSS
  budgets and `evidence/phase9/`.
- Close all provider/auth/model parity rows before Phase 10 integration work.

## Phase 10 — Blood extension system v2, packages, and content

### End product

- **Extension protocol v2.** Extend the framed sidecar protocol with bidirectional
  callbacks/notifications, streaming responses, concurrent request IDs, cancellation,
  deadlines, backpressure, bounded frames, and crash/restart isolation; preserve v1
  request/response plugins through an explicit compatibility path. Manifests declare API
  version, capabilities, permissions, dependencies, config schema, and integrity metadata.
- **Extension capabilities.** Third-party Blood plugins can register:
  - model-callable tools with JSON schemas, structured/text/image results, permissions,
    and both direct and Code Mode exposure;
  - slash commands with argument completion and prompt/message injection;
  - keyboard shortcuts and keybinding overrides;
  - lifecycle/agent events: session start/end, input, before/after tool call, tool result,
    model request/response, compaction, branch/session switch, reload/config, and
    user-shell events, with allow/modify hooks where safe;
  - custom model providers, model definitions, and auth/login flows;
  - MCP server registrations and Code Mode host functions/namespaces;
  - session state via branch-scoped custom entries;
  - UI components: dialogs, pickers, notifications, widgets, header/footer/editor
    replacements, and custom tool/message renderers through a safe host-mediated component
    tree protocol (no raw terminal writes).
- **Blood extension SDK and catalog.** Ship a Blood SDK package (framing, manifest
  helpers, tool/command/UI builders, test harness), plugin templates, working examples,
  conformance fixtures, and authoring documentation. Official first-party components
  (`harness-codemode`, `harness-mcp`, tool suite) dogfood the same API where practical.
- **Packages.** Add package commands (`install`, `remove`, `uninstall`, `list`, `update`,
  `config`) for packages bundling extensions, skills, prompts, themes, and provider/model
  data. Support local paths, git refs/commits, and verified catalog sources; pin versions
  and tree/artifact hashes; enforce immutable installs, dependency resolution, rollback,
  explicit trust, project scope, and no lifecycle scripts. Add update/reconcile and
  conflict diagnostics; expose installed resources through `/reload`.
- **Lazy skills.** Implement the Agent Skills directory/file format and discovery rules:
  advertise name/description metadata in the system prompt, load full instructions on
  demand via model tool/read or `/skill:name`, support frontmatter options (including
  model-invocation controls), bundled references/assets, and user/project/package scopes.
  Do not inject full bodies at startup. Trust and prompt-injection boundaries match other
  project content.
- **Prompt templates.** Markdown templates with frontmatter description/argument hint,
  complete substitution syntax, shell-like quoting, user/project/package/explicit-path
  discovery, `/name` completion, expansion before agent intake, extension-command
  precedence, and `--reload` semantics.
- **System prompt and context files.** Support system-prompt replacement/append files,
  nested context-file discovery with override/precedence rules, user/project scopes,
  `--system-prompt`, `--append-system-prompt`, and `--no-context-files`. Preserve trust
  gating, untrusted-data labeling, redaction, and the rule that injected blocks never enter
  session history. Support mid-session revocation/reload without process restart.
- **Themes and extension config.** Discover themes from user/project/packages, validate and
  apply them, support theme reload/selection, and expose strict plugin config schemas in
  the settings UI and CLI with fail-closed validation.

### Tests

- Protocol fuzz/property tests for malformed frames, partial reads, oversized payloads,
  version mismatch, unknown operations, reentrancy, cancellation, timeouts, slow/stuck
  plugins, crashes, restart backoff, and concurrent calls.
- Security tests: plugin permissions, project trust, env scrubbing, secret redaction,
  network/process approval, tool-call permission routing, session isolation, dependency
  tampering, and prompt-injected content unable to expand capabilities.
- UI protocol tests: safe text only, layout bounds/resize, focus/key routing, theme
  variables, renderer replacement, and no terminal injection.
- Package tests: install/update/remove/rollback, lock/hash verification, conflicts,
  project/global scopes, offline behavior, and no lifecycle execution.
- Skill/prompt/context tests: lazy metadata loading, `/skill:name`, model-invoked loading,
  full substitution/default/quoting, discovery precedence, trust revocation, and
  prompt-injection escalation resistance.
- Performance: resident extension dispatch overhead, lazy startup cost, hook latency, UI
  frame impact, and package install timing against budgets.

### Verification

- Run `blood check`/`lint`/debug+release tests across the workspace and all example
  plugins; extend gate records with extension conformance, hostile-plugin, and clean-room
  tests; record `evidence/phase10/`.
- Demonstrate a third-party plugin adding a tool, command, UI panel, and hook end to end in
  the built TUI/headless/ACP surfaces.
- Confirm full-body skill injection is removed and the current plan promise is met.

## Phase 11 — Blood tool suite and installer composition

### End product

- **Blood tool suite.** Replace optional external tool dependencies as the default with
  first-party pure-Blood tool executables/plugins sharing the capability contract and
  canonical output/error semantics:
  - `bgrep` — content search (regex/fixed strings, ignore/hidden/glob/type controls,
    multiline/encoding safety, output modes, bounded results);
  - `bfind` — file discovery (pattern/glob/type/depth/hidden/ignore, sort guarantees);
  - `bjson` — JSON query/transform/canonicalization with parity output validation;
  - `bpick` — fuzzy picker with parity matching/preparation rules;
  - `bdiff` — structured diff/edit support with round-trip verification;
  - `bweb` — approved web-search/HTTP capability plugin (off by default).
  Each tool has conformance fixtures, hostile-input tests, and measured native performance.
  Keep classic external adapters as explicit optional backends; no silent fallback.
- **Component installer redesign.** `harness install` becomes an interactive full-screen
  questionnaire (matching the reference installer/TUI visual language with HarneSSS
  branding) that asks what to install:
  - profile: `minimal`, `recommended`, `full-parity`, `custom`;
  - features/plugins: Code Mode, MCP, image support, local model router, web search,
    extensions/packages, content packs, and future first-party components;
  - tools: Blood equivalents (`bgrep`, `bfind`, `bjson`, `bpick`, `bdiff`, `bweb`) and
    optional classic adapters;
  - provider setup choices (catalog shipped with provider component; login/API-key setup
    can run after install or be deferred).
  Show each selection's purpose, download/install footprint, approximate startup/RSS cost,
  dependencies, and trust/permission implications before confirmation.
- **Installer mechanics.** Keep `--dry-run`, `--json`, `--yes`, `--profile`, `--plugin`,
  `--catalog`, and current flag semantics; add non-interactive selectors for features and
  tools. Detect existing tools, verify exact artifact hashes, install selected immutable
  components transactionally, write config/lock state, preserve idempotence, and roll back
  on failure/interruption. `doctor`/`status` report installed, enabled, missing, outdated,
  and misconfigured components. Disabled components advertise no tools and their commands
  fail closed.
- **Release archive composition.** The deterministic release archive bundles the core plus
  all official optional components and catalog; the bootstrap verifies the archive before
  extraction; the installer selects what is materialized/configured. Provider catalog data
  ships with the provider engine; optional components remain separate binaries/plugins.
- **Package-source integration.** Reuse Phase 10 package management for third-party
  packages and official component updates; keep release bootstrap downloads restricted to
  the pinned archive and local/verified catalog sources unless an explicit signed/pinned
  remote index policy is approved.

### Tests

- Shared conformance suite against every Blood tool and classic adapter: outputs, errors,
  cancellation, limits, permissions, path/symlink edge cases, Unicode, ignore rules, and
  differential output equality across implementations.
- Interactive installer PTY tests for navigation, selection toggles, plan review, abort,
  EOF, resize, and branding; non-interactive matrix across every profile/feature/tool
  combination.
- Clean-HOME clean-room installs for each profile: verify only selected components are
  present/enabled, status/doctor correctness, tool advertisement, no-tools for disabled
  features, rollback on hash/download/write failures, idempotent reinstall, and upgrade.
- Performance benchmarks for `bgrep`/`bfind`/`bjson`/`bpick`/`bdiff` against classic
  adapters and recorded baselines; startup/RSS delta with optional components absent vs
  present.

### Verification

- Run installer integration and clean-room suites in isolated HOME/XDG directories;
  exercise `--dry-run`/`--json`/`--yes` and capture PTY screenshots for the wizard.
- Verify release archive contents/hash and that a minimal install retains the baseline
  core size/startup budgets; record `evidence/phase11/`.
- Close installer and Blood tool parity rows before TUI/automation gates depend on them.

## Phase 12 — Automation and embedding surfaces

### End product

- **CLI parity matrix.** Implement the full reference CLI surface with matching defaults,
  help text, exit codes, and stdout/stderr hygiene: model/provider/thinking flags,
  tools/include-exclude flags, extension/skill/prompt/theme/context flags, session flags,
  `--print`/`--mode` (`text`/`json`/`rpc`), `--export`, `--list-models`, offline/verbose/
  TUI-mode options, auth/MCP/package commands, and `--`/piped-stdin/`@file` handling.
- **JSON event stream.** Freeze the complete event schema (message, tool, queue, retry,
  compaction, usage, session/model changes, extension/MCP/Code Mode activity, errors) with
  versioned contracts and golden fixtures.
- **RPC mode.** Long-lived JSONL command/response/event server over stdio with request IDs,
  asynchronous responses, backpressure, strict LF framing, extension UI records, session
  management, model/thinking/compaction/tool controls, abort, and state inspection.
- **Embedding SDK.** Blood library API exposing agent sessions, session manager/runtime,
  tools, models, resources, and event/control hooks in-process, with typed examples and
  docs; keep ACP as the language-independent interface.
- **ACP v2.** Extend ACP to expose new capabilities honestly: prompt image/audio only where
  supported, session tree/history replay, MCP/extension permission paths, cancellation,
  and version negotiation; keep v1 compatibility and strict stdout hygiene.
- **Share/export/network actions.** Configurable `/share` destinations (local bundle,
  private remote artifact destination) with explicit network approval, redaction, size
  bounds, and secret checks; export HTML/JSONL; `--export` CLI path.
- **Update/diagnostics commands.** `harness update`/self-update, `doctor`, `status`,
  version/changelog surfaces, and config inspection consistent with installer state.

### Tests

- CLI flag/command matrix goldens: every command/flag combination, help output, exit class,
  stdout purity (JSON/RPC), broken pipes, signals, stdin/CTTY detection.
- RPC protocol conformance: command correlation, asynchronous ordering, streamed events,
  backpressure, malformed input, extension UI responses, cancellation, session lifecycle,
  and reconnect/EOF handling.
- SDK tests mirror the CLI/ACP behavior from the same fake-provider sessions; trace
  equivalence across CLI, RPC, SDK, ACP, and TUI.
- ACP v2 conformance and v1 compatibility; capability negotiation and fail-closed
  unsupported requests.
- Share/update tests: permission denial, redaction/secret scan, network failure, rollback,
  offline update, checksum mismatch, and clean-room upgrade.

### Verification

- Run protocol/fixture gates and black-box drivers against released binaries; record
  `evidence/phase12/`.
- Close automation/CLI/RPC/SDK/ACP parity rows; document versioned contract changes.

## Phase 13 — Code Mode on Psychoscript

### End product

- **Pure-Blood runtime.** Pin the pure-Blood Psychoscript packages (compiler, bytecode VM,
  GC, snapshots, sessions, host bindings; MIT-licensed) in `package.lock`. It must build
  and pass its conformance suites with HarneSSS's pinned Blood toolchain; if toolchain or
  API compatibility requires changes, carry the smallest tested patch and record it.
  No FFI, no external JavaScript runtime, and no host filesystem/network/process authority
  inside the VM.
- **First-party component.** Ship Code Mode as the optional `harness-codemode`
  helper/plugin, linked directly against the pure-Blood Psychoscript core and loaded only
  when installed/enabled. It connects to the agent host through the extension/internal
  bridge; measure whether process bridging meets latency budgets (promote only the bridge
  seam to a native Blood interface if needed—never add a JS runtime to the core).
- **Model-facing tool.** Add the `codemode` tool with a confined JavaScript-subset
  language matching Psychoscript's supported syntax: top-level await/return/REPL final
  expression, async/await, classes, generators, promises, maps/sets, typed arrays,
  JSON, regex, and error values. No ambient network/filesystem/process/timers/imports;
  host globals and tool namespaces are the only escape.
- **Tool catalog and discovery.** Expose built-in tools, extension tools, and MCP tools as
  nested tool namespaces; support lazy namespace resolution, `api(...)`, `ALL_TOOLS`,
  `searchTools(query, opts)`, `describeTool(name)`, and `describeNamespace(name)` so large
  catalogs stay out of the prompt. Default MCP/extension deferred tools route through
  Code Mode; direct/hidden/deferred behavior integrates with Phase 14 exposure modes.
- **Script result contract.** Support `text()`, `image()`, `console` capture, structured
  tool results, full result access for scripts, and bounded model-visible output with a
  head/tail truncation marker plus full output file path. Support per-call/per-tool
  convenience `store`/`load` persisted as branch-scoped session entries, `models` for
  image/decision model calls, and extension-provided host functions/namespaces.
- **Limits and safety.** Enforce wall/active-time timeouts, max source bytes, output bytes,
  tool-call count, heap/object/string/array limits, step budgets, recursion/value-depth
  limits, and cancellation signals. Host tool calls go through the shared permission path
  (TUI/ACP approval prompts; headless `--yes` or fail-closed). No tool call may bypass
  audit/redaction; abort cleans up child tool processes.
- **Suspension and durable calls.** Use Psychoscript snapshots/session facilities to
  suspend/resume scripts across long or durable tool calls, persisting snapshots in
  session side files with build/format checks. Idempotent tools may be retried on resume
  with stable call keys; non-idempotent in-flight calls become explicit uncertain results
  and are never replayed. Branch state (`store`) is isolated per branch and restored on
  resume.
- **Hooks and extension seam.** Tool before/after hooks, call IDs/idempotency keys,
  extension globals, and permission denials behave consistently with direct tool calls;
  Code Mode scripts can call tools in parallel and filter large results before returning
  output to the model.

### Tests

- Run the complete Psychoscript conformance/language corpus plus HarneSSS host-integration
  tests on the pinned Blood toolchain; record any intentional compatibility limits in the
  parity manifest.
- Hostile/escape tests: attempted fs/network/process/timer/import access, prototype/value
  boundary tricks, huge strings/arrays/promises, recursion/step/timeout limits, regex
  pathologies within VM bounds, malformed snapshots, and invalid tool arguments.
- Tool integration: namespaces with tricky names, lazy namespaces, search/describe,
  parallel calls, permission deny/approve, cancellation mid-tool, per-tool timeout, output
  truncation, image/structured results, console/log redaction.
- Snapshot/session tests: suspend/resume across process, branch isolation, durable tool
  reconnect, idempotent retry, uncertain non-idempotent failure, snapshot corruption/build
  mismatch, session migration.
- MCP and extension integration tests: default codemode exposure, deferred/tool_search
  interplay, extension globals, decision/image models, and full result visibility.
- Performance: cold/warm VM start, compiled-plan cache, script execution, parallel tool
  fan-out, snapshot size/time, memory/RSS, and binary size; compare to component budgets
  and ensure core startup remains unaffected when Code Mode is not installed.

### Verification

- Run all Blood gates plus the pinned Psychoscript test corpus; drive Code Mode through
  TUI approval, headless `--yes`/deny, ACP, and RPC; verify snapshots and redaction.
- Record `evidence/phase13/` with benchmarks, memory, hostile tests, and parity rows.
- Close Code Mode rows before enabling default MCP/extension exposure in Phase 14.

## Phase 14 — MCP client

### End product

Chosen design combines the strongest parts of the reviewed reference MCP clients into one
strict, lean HarneSSS implementation:

- **Configuration and trust.** User-level and project-level strict JSON config for stdio
  (`command`, `args`, `env`, `cwd`, `enabled`, timeouts) and Streamable HTTP (`url`,
  `headers`, OAuth settings, timeouts). Support environment-variable and command
  interpolation, schema validation, project trust, and fail-closed diagnostics. Project
  configs cannot contain literal secrets or provider-token auth; a project entry with no
  connection fields may override only `enabled`, `exposure`, `toolExposure`, and
  `description` of a user-level server; otherwise it is a full definition. Reject legacy
  SSE transport. No shell command strings for stdio commands.
- **Transports and lifecycle.** Implement stdio and Streamable HTTP (no legacy SSE) with
  bounded JSON-RPC framing, per-server startup/catalog/execution timeouts, progress
  notifications resetting request timers, cancellation notifications, background
  connection at session start, bounded first-prompt wait for `direct` tools, lazy on-demand
  waiting for Code Mode/deferred tools, reconnect/backoff, shared resident connections for
  identical configs within a process, tool-list change handling, and stdio shutdown via
  stdin close → SIGTERM → SIGKILL to the process group. Log server diagnostics to a rotated
  redacted log file and show stderr tails in `/mcp`.
- **Protocol negotiation.** Start with the classic `initialize` handshake for maximum
  compatibility; if rejected, fall back to stateless `server/discover` negotiation for the
  newest revision; support explicit `auto`/`legacy`/newest overrides. Respond to workspace
  roots requests; fail closed on unsupported sampling; support MCP elicitation in the TUI
  as safe input forms/URL prompts and fail closed in headless/ACP. Follow list-changed
  notifications/subscriptions and refresh tools/prompts/resources without mutating earlier
  prompt-cached tool declarations.
- **Tool exposure and naming.** Canonical server/tool naming is collision-safe and
  normalized; internal/model names use `mcp__<server>__<tool>`; Code Mode presents tools
  under structured namespaces. Exposure modes: `codemode` (default when Code Mode is
  installed), `deferred` (loaded via `tool_search`), `direct` (declared alongside built-in
  tools), and `hidden`, with per-tool exact/glob overrides and precedence. Tool
  annotations (read-only/destructive/idempotent/open-world) are surfaced as permission
  hints only, never as authority. Initial direct-tool wait is bounded (target 10s);
  indirect namespaces wait on demand (target 60s).
- **Resources, prompts, instructions.** Provide resource tools for listing resources,
  listing templates, and reading a resource (text/image/binary handling with temp files),
  expose MCP prompts as slash commands with normalized names/arguments, and inject server
  descriptions/instructions into the system prompt in a bounded, cache-stable way. Omit
  unsupported UI-app resources unless a safe renderer exists.
- **OAuth and credentials.** Full OAuth support for remote servers: protected-resource and
  authorization-server metadata discovery with issuer validation, configurable metadata
  override, PKCE, Client ID Metadata Document and dynamic client registration with
  pre-registered-client support, loopback callback port/URL plus paste-redirect fallback,
  token refresh/scope escalation, per-server+URL credential storage (0600), logout, and
  provider-credential bearer injection only for user-level HTTPS/loopback configs. Explicit
  header auth / `oauth: false` remains available.
- **Permissions and results.** Every MCP tool call participates in the single permission
  path and audit hooks; calls from Code Mode carry parent call identity. Middle-truncate
  oversized results with a full temp-file path; scripts receive complete results. Retry
  resource reads once on transient 408/429/5xx; never retry tool calls. Bound memory,
  output, pagination, and concurrency; enforce cancellation and process cleanup.
- **Management install and UI.** `mcp add|remove|list|auth|login|logout|reconnect` CLI and
  `/mcp` TUI manager (status, tools, exposure, enable/disable, sign-in/out, reconnect,
  project overrides, stderr/log tail). Installer can include the MCP component; `doctor`
  reports configuration/auth/connection health.

### Tests

- Fixture stdio and HTTP MCP servers: legacy and newest protocol revisions, initialization
  fallback, list changes, pagination, progress/timeout, cancel, roots, resources,
  prompts, instructions, elicitation (TUI form/paste URL and headless refusal), unsupported
  sampling refusal, malformed frames, duplicate/oversized frames, and server crash/restart.
- OAuth mock authorization server: metadata discovery/issuer validation, PKCE, CIMD, DCR,
  pre-registered client, callback port/paste redirect, refresh, scope escalation, logout,
  secret redaction, credential file modes; header/provider-token auth restrictions.
- Permission/security tests: project trust, denied tools, annotation hints not authority,
  env scrubbing for stdio, no secrets in argv/logs/sessions/screenshots, no retries for
  tool calls, process-group cleanup on timeout/cancel.
- Exposure tests: codemode/deferred/direct/hidden, per-tool globs, collision naming,
  tool_search loading, Code Mode namespaces, prompt-cache-stable description updates.
- Performance: startup not blocked by MCP, background connect latency, tool-call overhead,
  concurrent calls, memory and log rotation; scorecard gate.

### Verification

- Run local fixture conformance offline; record manual live server evidence with sanitized
  logs; extend the gate and `evidence/phase14/`.
- Close all MCP parity rows (tools, resources, prompts, OAuth, manager, errors) before TUI
  parity sign-off.

## Phase 15 — TUI parity and HarneSSS branding

### End product

- **1:1 visual and interaction parity** for the reference terminal UI in layout, spacing,
  component hierarchy, color roles, typography roles, density, focus/selection states, and
  transitions, using HarneSSS's own wordmark, product strings, help/version text, and
  owned visual identity. No third-party artwork or copy.
- **Complete surfaces and states.** Startup/banner, chat transcript, markdown/code/table
  rendering, thinking blocks, tool calls/results, diff display, permission prompts,
  composer/editor (multiline, undo/history, external editor, selection/copy/paste,
  autocomplete for slash/commands/skills/prompts/@files), queue/steering indicators,
  spinner/status/footer (cwd, branch, session, model, thinking, context/token/cost usage),
  notifications/errors, search/scroll/copy, help/hotkeys/changelog/session info.
- **Pickers and overlays.** Model picker with search/metadata/capability/auth state,
  thinking picker, session picker (search/rename/delete/sort/name), tree/branch picker,
  settings panel covering parity settings, theme picker, provider login/logout (OAuth
  browser/device/paste and masked API keys), MCP manager, extension/package config and
  management, trust prompts, and export/share dialogs.
- **Input parity.** Complete keybinding matrix matching reference defaults, configurable
  `keybindings.json` with validation/reload, mouse press/wheel/region interactions,
  fullscreen and regular TUI modes, terminal image protocols (with resize/crop behavior),
  bracketed paste/large paste, clipboard/OSC52 fallback, suspend/resume, and terminal
  setup/documentation paths.
- **Extension UI.** Host-mediated safe component protocol renders custom extension
  dialogs, pickers, notifications, status widgets, header/footer/editor replacements, and
  custom tool/message renderers with HarneSSS theming, layout bounds, focus routing, and
  no raw terminal writes.
- **Theme parity.** Built-in themes plus user/project/package JSON themes, semantic color
  role mapping, invalid theme fail-closed behavior, live reload, and consistent branding
  assets in the default theme.
- **Performance.** Keep differential rendering, transcript virtualization, zero-allocation
  steady-state frames, and bounded resize/Unicode work. Streaming provider/Code Mode/MCP
  output must not block input; image decode runs off the render path. Preserve startup,
  idle RSS, frame/input latency, and memory budgets.

### Tests

- PTY golden-frame and interaction-script tests for every screen, overlay, picker, state
  transition, key chord, mouse event, resize, and terminal width/height/theme.
- Unicode/wide/combining/emoji/ANSI-injection tests; untrusted model/tool/file text safe
  rendering; permission prompt visibility/resolution; resume/branch hydration.
- Keybinding config validation/reload; mouse/image/paste/clipboard tests using recorded
  terminal byte fixtures; regular/fullscreen mode tests.
- Extension UI component tests across themes/sizes/focus; renderer replacement tests.
- Branding checks: HarneSSS product strings/wordmark/theme ownership; no third-party
  names/assets in rendered screens or help/about surfaces.
- Performance benchmarks: first frame, steady frame, input-to-paint, streaming updates,
  large transcript scroll, image display, idle RSS, startup.

### Verification

- Run the full PTY/visual suite on supported terminals/platforms and manually review
  captured frames/screens against the parity specification; keep captures under
  `evidence/phase15/` with neutral names.
- Confirm no TUI parity regression in scorecard/gates; close TUI parity rows.

## Phase 16 — Cross-platform, distribution, and update

### End product

- **Platform matrix.** Linux x86-64-v3 first (baseline), then Linux arm64, macOS arm64,
  Windows x86-64, and Termux. Add platform abstractions for descriptors/paths, process-group
  and job-object cleanup, signals, PTYs, shell discovery, terminal capabilities,
  clipboard/images, crypto helpers, and fixed host tool availability. Match reference
  platform behaviors, including Windows PowerShell tool/shell settings and platform path
  semantics.
- **Build/CI matrix.** Build, lint, test, and package on every platform with pinned
  toolchain metadata; add PTY/integration/provider-fixture/extension/installer lanes per
  platform; remove Linux-v3 assumptions or isolate them behind capability probes.
- **Installers and distribution.** Per-platform bootstrap scripts (POSIX shell/PowerShell),
  deterministic release archives and locks, optional component manifests, platform package
  manager integrations, self-update with checksum verification/rollback, offline mode,
  version/channel documentation, and published release workflow with reproducible artifact
  checks.
- **Update and rollback.** Self-update validates release metadata/checksums, replaces
  atomically with rollback on interruption/failure, keeps compatible catalog/package state,
  and reports component changes. Update commands share installer lock/transaction semantics.

### Tests

- Per-platform clean-room installs of every profile, optional component install/enable/
  disable/update/remove, bootstrap checksum/traversal/symlink rejection, upgrade/rollback/
  interruption, self-update, and offline/update-failure paths.
- Platform-specific process/shell/PTY/terminal/path/filesystem/security suites; Windows
  reparse points/reserved names/case-insensitivity; macOS/Linux symlink and process-group
  tests; Termux storage/terminal behavior.
- Platform startup/RSS/binary-size scorecards and terminal setup matrix tests.

### Verification

- Run full gates on every claimed platform in CI (or record exact external-runner gaps);
  publish artifacts under pinned release locks; record `evidence/phase16/`.
- Close platform/distribution parity rows.

## Phase 17 — Parity closure, hardening, performance, and first public release (0.1.0)

### End product

- **100% parity closure.** Every `docs/parity.md` row is verified complete with tests,
  evidence, performance numbers, and documented intentional differences (if any). Run a
  fresh reference-behavior audit and close all gaps; no row marked partial.
- **Performance and leanness audit.** Full scorecard across startup, idle RSS, TUI
  frame/input latency, provider streaming, tool dispatch, Code Mode, MCP, extension
  overhead, session resume, package/installer timing, binary sizes, and LOC per component.
  Prove optional components do not burden absent-feature startup/RSS and prune dead code,
  duplicate abstractions, copies, and allocations. Record measured caps and decisions.
- **Security and robustness.** Complete fuzz/seeded property lanes, hostile-input and
  permission-bypass matrices, plugin/extension trust tests, provider/MCP auth redaction
  audits, crypto review, dependency/toolchain locks, and an independent review; keep
  explicit non-sandbox/non-signature limitations documented.
- **Contracts and documentation.** Bump/freeze v2 contracts and manifest; migration guide
  from 0.1.0; complete docs for parity status, providers/auth, installer/features, Blood
  tools, extensions/SDK, packages, skills/prompts/context, Code Mode, MCP, sessions,
  CLI/RPC/SDK, TUI/keybindings, platform/installation, security, benchmarking, and
  troubleshooting.
- **Naming and release audit.** Verify new source, fixtures, docs, and commit messages
  contain no other harness/agent/product names; audit help/version/TUI branding. Publish
  0.1.0 release artifacts, locks, CI status, and acceptance record.

### Tests

- Full workspace gates: `blood check`, `blood lint`, `blood test` (debug/release/seeded/
  fuzz/sanitizer lanes), all plugin/component gates, provider fixtures, MCP fixtures,
  Code Mode corpus, PTY/visual/branding suite, cross-platform clean-room, installer/
  package update matrix, and scorecard regression budgets.
- End-to-end user journeys on every platform from a clean install: configure provider/auth,
  select features/tools in installer, complete coding task with parallel tools/compaction,
  use skills/prompts/extensions, run Code Mode with MCP tools, suspend/resume session,
  export/share, RPC/ACP/SDK clients, update and roll back.
- No forbidden-name grep gate over tracked files and commit messages for newly added
  content; secret/redaction scan over all evidence artifacts.

### Verification

- Reproduce the complete release gate locally and in CI; record `evidence/phase17/` with
  acceptance, inspection, scorecard, clean-room, hostile tests, and independent review.
- Obtain explicit release acceptance; confirm all parity rows closed, budgets met, and
  contracts frozen before tagging 0.1.0. The 1.0 version remains a future milestone after the external platform and ecosystem gates close.

## Evidence and gate policy

Every phase follows the repository's established evidence discipline: decisions and
measurements append to `docs/decisions.md`; produced artifacts live under
`evidence/phaseN/`; benchmark scripts verify outputs and record variance, host, toolchain,
page-cache state, and CPU pinning; no “fastest”/“smallest” claim is made beyond measured
workloads. New feature rows may not be marked done without a passing test, a measured
budget, and a clean-room or built-binary check appropriate to the phase.
