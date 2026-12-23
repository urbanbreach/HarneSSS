# HarneSSS implementation plan

## Phase 0 — Lock the scope and prove the critical paths

### End product

- A short decision record establishes:
  - The provisional command name `harness` and the project name HarneSSS.
  - The initial support matrix. The first verified target is Linux x86-64-v3 only; macOS, Windows, and other Blood targets are explicit later additions and are not claimed until built and tested there.
  - The first real model provider, a second provider used to validate the provider boundary, and the supported authentication methods.
  - The license, compatibility policy, and the stability promise for configuration, session, extension, and headless API formats.
- The scope is a small native coding harness, not a cloud platform. The core excludes GUI code, payments, remote execution, multiple bundled agent harnesses, subagents, plan mode, and Code Mode. Those may only be proposed later as separate extensions.
- The reference decisions are explicit:
  - From [R3](https://github.com/redacted/R3): a minimal extensible core, optional features, packaged extensions/skills/prompts/themes, and a differential TUI.
  - From [R1](https://github.com/redacted/R1): one native binary, scriptable headless commands, strict startup benchmarks, lazy extension loading, and an embeddable core.
  - From [R2](https://github.com/redacted/R2): append-only durable sessions, snapshots, side storage for large outputs, and reducing tool output before it enters model context. Its cloud, payment, and multi-harness scope is not copied.
- Small executable spikes prove the risky Blood paths before their design is adopted:
  - `pkg/tui`/`pkg/terminal`: differential rendering, bounded viewport output for long lines and large transcripts, Unicode widths, resize, exact paste, and untrusted-terminal-input sanitization. Full transcript virtualization is a Phase 1 requirement, not a Phase 0 claim.
  - Process and PTY execution: streaming output, cancellation, timeout, exit status, and broken pipes.
  - Provider transport: streamed responses, server-sent events, tool-call fragments, cancellation, and error mapping.
  - Extension transport: versioned binary frames, lazy persistent sidecars, malformed input, and crash isolation. Compare this with in-process calls and Blood `dylib`; the default recommendation is in-process core built-ins plus sidecar plugins, with no dynamic native ABI unless the spike shows a material benefit and an acceptable isolation model.
  - Session storage: sequenced length-framed appends, truncated-tail recovery, refusal of ambiguous mid-log corruption, snapshots, and tail-only resume. Large-output side files are implemented and tested in Phase 2.
- The repository uses small Blood packages at actual capability and deployment boundaries: pure framing, core, app/TUI, test-only PTY, and declared sidecar entries. `app/main.blood` is the composition root. Package-local capability grants are rejected by Blood 0.0.19, so external authority stays on direct dependency edges and the composition root explicitly provides terminal services. There are no empty `util`, `common`, or `misc` dumping grounds and no generated-source layer.
- A benchmark and size harness records machine, OS, CPU, Blood version, build flags, explicit page-cache state, run count, variance, and comparable reference results. Phase 0 covers warm startup, fresh-configuration startup with a warm page cache, differential frames, idle/external RSS, binary size, streaming render overhead, sidecar versus in-process dispatch, heap allocations, and buffer copies. First-frame/input-to-paint, production tool dispatch, search fixtures, and session append/resume performance are forward phase gates. A true cold-page-cache run requires a supported clean environment and remains a final clean-room gate; fresh HOME is never labeled as a cold page cache. Numeric performance and LOC budgets are set from these measurements, not guessed.
- The recorded production security baseline denies network, process execution, writes outside the workspace, and project-supplied extensions until explicitly allowed; implementing that permission layer is a Phase 2 gate. Phase 0 packages instead prove explicit capability declarations and least-privilege plugin dependencies. Blood cryptography and TLS remain blocked from production use until independently audited and approved; otherwise an audited external or system implementation is required.

### Tests

- Each retained spike has executable tests for its success path and at least one corruption, cancellation, or hostile-input path.
- TUI spikes cover wide/combining characters, control sequences, tiny terminals, resize, long lines, and large transcripts.
- Process spikes cover cancellation while blocked, timeout, large stdout/stderr, and child exit without an EOF hang.
- Extension spikes cover malformed frames, oversized frames, version mismatch, unexpected exit, and slow or stuck plugins.
- Session spikes cover truncation at every byte boundary, partial appends, snapshot plus tail recovery, and duplicate-record detection.
- Benchmark repeats establish that measurements are stable enough to support a decision.

### Verification

- Run `blood test` for every retained spike and inspect the actual benchmark output rather than relying on assumptions about Blood or the reference tools.
- Record an accept/reject decision for each spike, including measured cost and added complexity.
- Confirm the provider, platform, extension transport, security approach, initial plugin catalog, performance budgets, and LOC budget in the decision record before starting the vertical slice.
- Reproduce the reference comparison on the same host with release builds and interleaved baseline/challenger runs. Do not use the phrase “fastest harness” until the final comparative gate passes.

## Phase 1 — Build the smallest core and R3-style TUI vertical slice

### End product

- A developer-only native binary can complete one real coding-agent round trip: user input → streamed model response → one native read-file tool call → tool result → streamed final response.
- The agent core is a deterministic event-driven state machine independent of the TUI. It supports cancellation, provider errors, malformed streams, a turn limit, and ordered tool results.
- One real streaming provider and a deterministic fake provider implement the same narrow provider contract. A second provider is not added until Phase 2 proves whether the contract is sufficient.
- The first TUI uses Blood `pkg/tui` and `pkg/terminal` with:
  - Full-screen, differential cell rendering and batched terminal writes.
  - A virtualized transcript rather than redrawing or retaining rendered copies of every line.
  - Streaming text, a multiline input editor, history, scrolling, basic slash commands, busy/idle status, resize handling, and clean quit/cancel behavior.
  - Width-aware Unicode rendering and sanitization of model/tool/file text before terminal display.
- A minimal `harness ask --json` drives the same core without TUI code. It exists to make the core testable and embeddable, not to become a second agent implementation.
- `main.blood` only wires components. There is one implementation of the agent loop, one event schema, and no abstraction without a real second implementation or a test fake. The phase stays within its measured LOC budget.

### Tests

- Scripted fake-model tests verify event order, streamed fragments, tool-call arguments, tool results, final output, cancellation at every state, turn limits, and provider failure mapping.
- Provider parser tests use recorded fixtures for split JSON, split event boundaries, malformed data, authentication failures, and connection loss.
- Read-file tests cover empty, binary, large, missing, unreadable, and out-of-workspace files.
- Headless TUI tests assert screen snapshots and emitted terminal bytes across widths, Unicode, long transcripts, resize, paste, scrolling, and cancellation. An unchanged frame emits zero bytes.
- End-to-end tests drive the built binary through a PTY and through `ask --json`, using the fake provider and checking identical core event traces.

### Verification

- Run `blood test`, build the actual executable, and complete the scripted round trip through both the TUI and headless interfaces.
- Inspect a screen recording or byte log to confirm that streaming and scrolling update only changed cells.
- Run `blood profile <entry> --alloc` and the Phase 0 benchmarks. Meet the first-frame, input-latency, memory, and allocation budgets or explicitly revise the design before adding features.
- Report source LOC with `tokei` and remove or merge any module that does not earn its boundary.

## Phase 2 — Complete the minimal coding loop and durable local sessions

### End product

- The native core gains only the essential coding tools: read, list, structured edit/write, and shell execution with working-directory, environment, timeout, output-limit, and cancellation controls. Search remains behind the capability interface for Phase 3 backends.
- Every action passes through one permission layer. The default asks before writes, shell commands, network access, and paths outside the trusted workspace; the UI shows the exact action before approval.
- A second real provider passes the same provider contract suite as the first. Tool schemas and streaming events are normalized without provider-specific logic leaking into the agent loop or TUI.
- Credentials come from environment variables, a protected config file, or the platform credential store. Secrets are redacted from logs, sessions, errors, and crash reports.
- Sessions use a simple append-only local log with periodic snapshots and side files for large tool outputs. Resume reads a snapshot plus the tail rather than replaying the whole history. No database is added unless measurements demonstrate a need.
- Incomplete streams are not committed as completed messages. Side-effecting operations carry idempotency identities so resume does not intentionally execute them twice.
- Context compaction is separate from durable storage: compacted model context never deletes the full session record. Large tool outputs are bounded, referenced, and optionally reduced before entering model context.
- Configuration follows XDG directories, with explicit project-level overrides under `.harness/`; project configuration cannot silently grant itself additional privileges.

### Tests

- Tool tests use `MemFs` and `TempDir` for successful reads/edits, patch conflicts, non-UTF-8 data, large files, path traversal, symlink escapes, and write denial.
- Shell tests cover exit codes, stdout/stderr ordering, environment redaction, timeout, cancellation, output limits, and child-process cleanup.
- The provider contract suite runs against both real provider adapters using recorded fixtures; live credentials are not required in CI.
- Session property and fuzz tests cover arbitrary truncation, corrupted frames, snapshot/tail equivalence, crash recovery, large side outputs, compaction, and resume equivalence.
- Permission tests verify that malicious file contents, tool output, and project instructions cannot approve themselves or expand filesystem/network/process privileges.
- Side-effect recovery tests prove that an interrupted operation is either safely resumed or reported as uncertain rather than silently repeated.

### Verification

- Run `blood test` and `blood test --release`, including seeded session and parser fuzz cases with replay of any failure.
- Use the built harness to modify a fixture repository, run its tests through the shell tool, save the session, resume it, and issue a follow-up edit. Verify the final files and event log independently.
- Compare resumed and uninterrupted sessions from the same snapshot and inputs; their visible messages, tool results, and file effects must match.
- Benchmark session append and resume on small and large fixtures. Confirm that resume stays within budget and does not read the full history after a snapshot.
- Recheck performance, binary size, dependencies, and LOC before allowing extension work to begin.

## Phase 3 — Add extensions, the official catalog, and the first public installer

### End product

- A versioned extension contract defines identity, API version, entry point, provided capabilities, requested permissions, dependencies, integrity metadata, and configuration schema. Installed versions and hashes are pinned in a lockfile.
- Extensions support discover, install, enable, disable, update, remove, and `doctor` operations. Project-supplied extensions require explicit trust; installation never runs arbitrary package lifecycle scripts.
- Use the transport selected in Phase 0. The recommended design keeps hot core paths in process and starts optional sidecar plugins lazily, keeps them resident while in use, and provides timeouts, cancellation, restart backoff, protocol negotiation, and crash isolation.
- Official Blood plugins are separate small packages/binaries. Classic-tool adapters implement the same conformance suite, so switching backends does not change agent-loop or TUI code.
- The first author-curated catalog contains a small set of capabilities with selectable backends:

  | Capability | Blood choice | Established modern choice | Provisional default |
  |---|---|---|---|
  | Content search | `pkg/walk` + `pkg/regex` | `ripgrep` (`rg`) | Fastest backend passing identical correctness and ignore-file fixtures; `rg` until native parity is proven |
  | File discovery | `pkg/walk` | `fd` | Fastest backend passing identical traversal and ignore-file fixtures |
  | JSON query/format | `std.json` | `jq` | Blood native |
  | Fuzzy picking | `pkg/fuzzy` + native TUI | `fzf` | Blood native inside the TUI |
  | Structured diff/edit | `pkg/diff` | `git diff`; optional `delta` display | Blood native for model edits |
  | Web search/HTTP | Official Blood `web-search` extension | Provider API through an audited HTTP implementation or `curl` adapter | Disabled until a provider and authentication are configured; no unaudited Blood TLS |

- Additional catalog entries, such as `yq`, `taplo`, `bat`, or Tree-sitter highlighting, must each add a conformance suite and a measured benefit before installation options are exposed.
- Legacy `grep`, `find`, `vim`, `sed`, and `awk` are not offered as replacement harness providers. This does not restrict commands a user chooses to run in their own shell.
- The first public installer is released only now, after plugin selection works end to end. Earlier binaries remain developer-only.
- `harness install` provides interactive and unattended installation with these profiles:
  - **Minimal:** native core only; no optional extensions.
  - **Recommended:** the fastest passing search/file backends plus native JSON, fuzzy picking, and diff support; web search remains off until authenticated.
  - **Blood-only:** native backends wherever correctness, security, and performance gates pass; any external fallback is explained explicitly.
  - **Classic:** established modern executables such as `rg`, `fd`, and `jq` behind the same Blood core and extension contract.
  - **Custom:** an independent Blood/classic choice for every capability and explicit plugin selection.
- The installer detects existing tools, offers pinned official plugins, records defaults, and supports `--dry-run`, `--json`, `--yes`, `--profile`, `--set capability=backend`, and `--plugin id@version`.
- A tiny bootstrap only downloads, verifies, and launches the pinned installer binary. Installation is idempotent, supports rollback, writes only approved XDG/project locations, and uses audited checksum/signature implementations.
- `harness doctor` reports missing tools, version mismatches, permission problems, plugin health, and configuration errors without changing the system.

### Tests

- Run one extension conformance suite against every backend for a capability; compare results, errors, cancellation, output limits, and permission behavior.
- Test plugin discovery, version negotiation, malformed messages, oversized messages, crashes, hangs, restart, disable during a call, and removal while inactive.
- Test web search against a fake provider; test `rg`, `fd`, `jq`, and native backends against shared fixtures. CI needs no live web credentials.
- Run the installer matrix in clean temporary HOME/XDG directories and clean supported OS environments: every profile, every backend choice, existing/missing tools, offline mode, bad hashes, denied writes, paths containing spaces, and unattended operation.
- Verify reinstall is a no-op, changing a backend preserves core functionality, failed installation rolls back, and project plugins cannot install or execute without trust.
- Verify secrets and tokens never appear in installer output, logs, lockfiles, or world-readable files.

### Verification

- From a clean environment, run the actual bootstrap, select each profile, install the chosen plugins, run `harness doctor`, and complete a real fixture coding task with each selected backend.
- Inspect the resulting config and lockfile to confirm that only requested components and permissions were installed.
- Repeat installation with identical choices and confirm no changes; repeat with a forced download/install failure and confirm the previous working installation remains usable.
- Run `blood test` across the workspace and every official plugin, then test the built artifacts rather than relying only on `blood run`.
- Measure plugin startup and dispatch overhead against in-process calls. If the transport misses its budget, change the transport or backend before expanding the catalog.

## Phase 4 — Finish the TUI and scriptable surfaces without growing the core

### End product

- The R3-inspired TUI is feature-complete but still sparse: multiline editing, paste, history, completion, slash commands, transcript search/scroll/copy, session resume, provider/model selection, tool diffs, permission prompts, plugin management, themes, and clear recoverable errors.
- Long transcripts remain virtualized; streaming tokens, tool output, and permission prompts use the same event stream as headless mode. Untrusted text is always rendered through safe text paths.
- R3-style skills, prompt templates, and themes are installable extension content. Skill names/descriptions load lazily and full instructions load only when selected. Nested `AGENTS.md` instructions follow the same trust boundaries as other project content.
- MCP and subagents are optional extensions only if they pass the same conformance, security, performance, and LOC gates; neither becomes core scope by default.
- Headless commands support `ask`, `ask --json`, `resume`, `status --json`, and `doctor --json`, with stable stdout/stderr separation and exit codes.
- An Agent Client Protocol server over stdio exposes the same core to editors and a future GUI. The TUI, CLI, and ACP server are thin adapters over one agent core, not separate implementations.
- The public core boundary is limited to stable event, tool, session, and provider contracts needed by these adapters.

### Tests

- Golden and property-based TUI tests cover terminal sizes, Unicode, ANSI hazards, streaming tokens, long transcripts, resize, paste, keybindings, scrolling, copying, themes, and cancellation.
- CLI golden tests verify JSON schemas, diagnostics on stderr, exit statuses, broken pipes, and resume behavior.
- ACP conformance tests cover initialization, capabilities, streaming updates, tool approval, cancellation, session resume, disconnects, and protocol version errors.
- The same scripted model session must produce equivalent core event traces through TUI, CLI, and ACP adapters.
- Skills/instructions tests verify lazy loading, nested instruction precedence, disabled extensions, and resistance to prompt-injection-driven privilege escalation.
- PTY end-to-end tests cover representative coding tasks, interruption, permission denial, plugin failure, and resume after restart.

### Verification

- Run `blood test --release`, CLI end-to-end tests, ACP conformance tests, and PTY tests against the built binary.
- Manually exercise the actual TUI on every supported OS and the declared terminal matrix; verify display, input, copy/paste, resize, cancellation, and resume.
- Compare TUI and headless event traces for the same fake-provider session and investigate every semantic difference.
- Run large-transcript and streaming benchmarks. Meet frame, input, memory, allocation, and startup budgets without disabling correctness checks.
- Review LOC and module boundaries; merge or remove code before adding any new extension category.

## Phase 5 — Harden, prove performance, release, and freeze the core/TUI before GUI work

### End product

- Release builds use measured Blood optimization settings, including thin LTO and optimization level 3 where supported. PGO, SIMD, allocation reuse, and other complex optimizations are accepted only when benchmarks and reference-equivalence tests show a material win.
- Steady-state rendering, streaming, and tool-dispatch paths avoid hidden clones and unnecessary allocations through borrowing, buffer reuse, batched writes, virtualization, and lazy loading. Private test wrappers use `@budget` to prevent avoidable heap allocations or buffer copies.
- A reproducible scorecard compares HarneSSS with R1, R3, and R2 on equivalent workloads and the same host. It reports cold/warm startup, first frame, input latency, idle RSS, binary size, tool overhead, search performance, session resume, allocations, copies, and variance. “Fastest” is claimed only for workloads actually won and independently reproduced.
- Blood TLS/cryptography is either independently audited and explicitly approved or replaced by an audited implementation before release. Dependency pins, artifact verification, credential handling, plugin permissions, and project trust have completed security review.
- CI runs the supported OS/architecture matrix, clean installer tests, extension conformance, release tests, binary-size checks, and benchmark regression gates.
- Minimal documentation covers installation, profiles, Blood/classic backend choices, configuration, permissions, sessions, plugin authoring, conformance testing, benchmarking, security, and troubleshooting.
- Core, TUI, configuration, session, extension, CLI, and ACP contracts are versioned and frozen for the release. The GUI-ready deliverable is a stable embeddable core/ACP boundary with no GUI implementation in this plan.

### Tests

- Run the complete debug and release suites, seeded/property/fuzz tests for parsers and session/IPC frames, extension conformance, installer rollback, and clean-artifact end-to-end tests.
- Security tests cover permission bypass, symlink/path traversal, malicious project configuration, hostile plugins, prompt injection, secret leakage, corrupt downloads, and replayed side effects.
- Every optimized kernel has a scalar or otherwise independent reference test, including edge cases and randomized differential cases.
- Benchmark tests interleave baseline and challenger, report variance, verify equivalent output, and reject regressions beyond the agreed budget.
- Clean-room tests install only released artifacts, run `doctor`, execute a coding task, install/switch/remove a plugin, resume a session, and roll back an upgrade.
- An external test client drives the frozen core through ACP without access to TUI internals, proving the GUI boundary is usable.

### Verification

- For every shipped entry, run the final Blood gate: `blood check`, `blood lint`, `blood test`, `blood test --release`, and `blood build --lto thin --opt 3` with the approved target settings.
- Run `blood profile <entry> --alloc`, `--heap-live`, and relevant line/assembly inspection on measured hot paths; run `blood bench --compare <baseline>` and the external startup comparison suite.
- Reproduce the complete user workflow from the clean installer on every supported platform: choose tools/plugins → run `doctor` → complete a TUI coding task → resume through headless mode → switch a backend without changing core code.
- Inspect the saved release artifacts, config, lockfile, session log, documentation, LOC report (`tokei`), dependency list, and benchmark report for correctness and completeness.
- Obtain explicit acceptance of the performance, security, correctness, and size gates. Only after that acceptance may a separate GUI phase be planned against the frozen core/API.
