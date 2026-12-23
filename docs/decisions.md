# Phase 0 decision record

## Scope and compatibility

- **Command:** `harness`; **project:** HarneSSS; **initial version:** 0.1.0; **license:** MIT.
- **Initial verified target:** Linux x86-64-v3 only, on the recorded host. No macOS or Windows support is claimed until those targets are built and tested.
- **Providers:** an OpenAI-compatible streaming provider first and Anthropic second, both using API keys. Recorded fixtures and a deterministic fake provider are the CI boundary; live credentials are not required.
- **HTTPS:** system `/usr/bin/curl` with the host libcurl/OpenSSL stack. Blood TLS and cryptography are not used for production transport. The external stack still receives the Phase 5 security review before release.
- **Compatibility:** pre-1.0 APIs may change with explicit release notes. Persisted frames and extension messages carry format version 1; readers reject unsupported versions rather than guessing.
- **Security boundary:** Phase 0 packages declare explicit capabilities; the echo plugin depends only on framing and stdio. Independent Phase 1 review removed unused core `.Stdio` production access and `.Clock/.Net/.Tty/.Random/.Scheduler` test access; core now declares only `.Process/.Fs` plus test-only `.Env`. The production permission layer, project trust, secret redaction, and path/network/process approval defaults are Phase 2 gates, not claims about the current spike.

## Architecture decisions

| Area | Decision | Evidence |
|---|---|---|
| Package layout | Separate `frame`, `core`, `app`, test-only `pty`, and declared sidecar packages at real capability/deployment boundaries; do not merge them into a monolith | `workspace.blood`, `*/package.blood` |
| Agent surfaces | One event-driven core with TUI, headless CLI, and later ACP adapters | Phase 1 entry criterion |
| Extension transport | **Accept** lazy persistent sidecars for optional/isolatable tools; **reject** them for hot in-process paths. Blood 0.0.19 exposes no runtime `dlopen`/`dlsym` equivalent | `core/extension/`, `plugin/echo/`, `extension/`, `evidence/phase0/sidecar.json` |
| Wire format | Magic `HNS1`, version, reserved header bytes, u64 little-endian length, CRC32C, then payload; CBOR where structured data is needed; 64 MiB maximum; encode and decode both reject oversize | `frame/frame.blood`, `frame/` tests |
| Session format | Sequenced checked frames in an append-only log; recovery truncates an invalid tail but refuses corruption followed by later valid frames; atomic snapshots plus tail-only resume | `core/session/session.blood`, `core/session/session_tests.blood` |
| Checksums | CRC32C for accident detection only, never authenticity or security | `frame/frame.blood`; artifact signatures remain a Phase 3/5 requirement |
| TUI | Blood `pkg/tui`/`pkg/terminal`, retained frames and differential output. Phase 0 proved bounded viewport rendering and sanitization but not virtualization; Phase 1 implemented the hosted virtualized slice recorded below | `app/ui/`, `app/bench/micro.blood` |
| PTY | Test-only external `pkg/pty`; production shell tools use controlled pipes unless a PTY is explicitly requested. FFI allowlist: `blood_pty_*`, `read`, `write`, `close`, `poll`, `fcntl`, `usleep`, `kill` | `pty/package.blood`, `pty/pty_tests.blood` |
| Source size | No `util`/`common`/`misc` modules, no generated-source layer, no abstraction without a second implementation or fake; spike-only code must be pruned or replaced as production code arrives | `bench/loc.py`, phase LOC gates below |

## Initial author-curated catalog decision

This is the Phase 3 catalog contract, not a claim that these integrations already exist. Every backend must pass the same correctness, cancellation, permission, and performance fixtures.

| Capability | Blood choice | Modern external choice | Provisional default |
|---|---|---|---|
| Content search | `pkg/walk` + `pkg/regex` | `ripgrep` (`rg`) | Fastest correct backend; `rg` until native parity is proven |
| File discovery | `pkg/walk` | `fd` + `stat` | Blood native, measured fastest on all Phase 3 fixtures; `fd` remains the classic alternative |
| JSON query/format | `std.json` | `jq` | Blood native |
| Fuzzy picking | `pkg/fuzzy` + native TUI | `fzf` | Blood native inside the TUI |
| Structured diff/edit | `pkg/diff` | `git diff`; optional `delta` display | Blood native for model edits |
| Web search/HTTP | Official Blood `web-search` sidecar | Provider API through audited HTTP or `curl` adapter | Disabled until provider/authentication is configured; no unaudited Blood TLS |

Installer profiles are **Minimal**, **Recommended**, **Blood-only**, **Classic**, and **Custom**. Legacy `grep`, `find`, `vim`, `sed`, and `awk` are not replacement harness providers; arbitrary user shell commands remain unrestricted by that catalog rule.

## Performance and size gates

These are measured gates on the recorded host, not estimates. A missed gate blocks the phase until the implementation or the recorded decision changes. “Fastest” requires winning equivalent workloads against R1 and the other measured harnesses; partial wins are reported as partial wins.

| Metric | Gate | Current Phase 0 result | Status |
|---|---:|---:|---|
| `--version` median / p95 | ≤ 1.5 / 2.0 ms | 1.040 / 1.196 ms | Pass; R1: 0.787 / 0.940 ms, so HarneSSS is slower |
| `--help` median / p95 | ≤ 1.5 / 2.0 ms | 1.035 / 1.352 ms | Pass; R1: 0.837 / 1.059 ms, so HarneSSS is slower |
| `status --json` median / p95 | Record stub baseline only; real status gate is Phase 4 | 0.964 / 1.202 ms | Informational hardcoded Phase 0 stub; **not a product status result** and not compared with reference commands |
| Fresh-HOME `--version` p95 | ≤ 2.0 ms | 1.290 ms | Pass; fresh config, warm page cache; R1: 1.031 ms |
| CLI maximum RSS | ≤ 4096 KiB | 1764 KiB | Pass |
| Optimized binary size | ≤ 2 MiB | 104,680 bytes | Pass |
| Unchanged TUI frame | 0 emitted bytes | 0 bytes (`TestApp.draw` returns ANSI byte count) | Pass |
| 24-row, 80x24 TUI frame p95 | Do not use the Phase 0 value | 16.325 µs recorded | **Invalid:** identical redraws emitted zero bytes; superseded by the Phase 1 alternating-frame benchmark |
| 24-row TUI allocations / copies | Do not use the Phase 0 value | 0 / 0 recorded | **Invalid for frame work:** the timed iterations were no-ops |
| Frame round-trip | Record baseline and prevent regression | 81.466 ns median, 82.135 ns p95; 2 allocations, 96 heap bytes, 0 copies per timed iteration | Baseline recorded |
| Sidecar transport spike | p95 ≤ 5 ms, excluding tool work | 11.194 µs p95; 9.755 µs median; 30/30 checksums | Spike passes; production dispatch gate remains forward |
| In-process framing comparison | Record baseline | 0.134 µs p95; 0.117 µs median | Sidecar/in-process median ratio: 83.43x; keep hot paths in process |
| Native tool dispatch overhead | p95 ≤ 100 µs, excluding tool work | 11.935 µs p95 for the complete warm parse+resolve+dispatch+read path, including tool work; two validated 100-iteration runs | Pass; conservative full-path measurement |
| Snapshot plus tail resume | p95 ≤ 50 ms; no full-history replay | Correctness/tail-read spike only; no performance run | Forward gate |
| Search backends | Within 10% of fastest correct backend on identical fixtures | Not implemented | Forward gate |
| Total source code including tests/tools | Phase 1 ≤ 3500; Phase 2 ≤ 10000 (recorded re-baselines below); Phase 3 ≤ 8000; Phase 4 ≤ 11000; release ≤ 13000 lines | **2761 code lines**, 3130 total lines, 36 files | Phase 0 recorded; later gates forward |

The provisional Phase 1 ceiling was 2500 lines before the required hostile-path tests and real transport spikes existed. Phase 0 measured 2683 lines after removing a redundant fixture and 2761 after adding the final hostile-path tests and total-deadline handling, so that obsolete ceiling would reward deleting safety evidence. The Phase 1 ceiling is transparently re-baselined to **3500**, with only 739 lines of headroom; Phase 1 must prune or replace spike-only scaffolding. The Phase 2–release ceilings and the final 13,000-line release limit are unchanged. These are ceilings, not targets. The current reference source-size comparison is recorded below and must be recomputed for the final release.

## Reference position

The primary target is **R1 0.0.21**. R2 0.7.0 (`ef8a70531bbd`) is the secondary native target. R3 1.10.0, R4 0.179.0, R6 1.64.0, and R5 2.6.7 were also measured.

In the authoritative 30-run post-restructure comparison, no acquired reference was faster than R1 on equivalent `--version` or `--help`. HarneSSS passed its absolute startup/RSS/binary gates and was faster than R2, R3, R4, R6, and R5 on those two commands, but **remained slower than R1 on both**. No overall fastest claim is made. Reference status workloads are not equivalent and are not timed comparatively.

### Source-size position

Phase 0 HarneSSS had **2761 code lines including tests and development tools**. The reference counts below use tokei 15 at the recorded shallow-clone commits and include every tracked source file recognized by tokei, including tests and vendor files. HarneSSS is smaller than every all-tracked total. This is not a runtime-only comparison: unrecognized tracked files contribute zero, reference inline tests remain included, and HarneSSS uses its documented Blood counter because tokei has no Blood definition.

| Repository | Commit | All tracked source code lines |
|---|---|---:|
| R3 | `1d0af9bd082f` | 1,757,566 |
| R1 | `1613b10da563` | 2,069,035 |
| R2 | `dd5a0d961cb2` | 7,009,747 |

`bench/reference_loc.py` reproduces `evidence/phase0/reference-loc.json`: it verifies each commit and clean clone, runs tokei with `--hidden --no-ignore`, and proves every counted path is tracked. The earlier unsupported production-subtotal report was removed rather than retained without its generator; no precise runtime-only ratio is claimed.

## Measurement integrity

- Initial pure-Python RSS measurements were discarded because forked children inherited Python's high-water mark.
- The saved runner uses C `posix_spawn` + `wait4`; 30 measured repetitions are interleaved with isolated HOME/XDG directories and a dead-proxy network tripwire.
- Every warmup and measured run verifies exit status and stdout/stderr SHA-256/byte equality. Runner errors and capture cleanup are checked.
- Build flags, deterministic shuffle seeds, tool hashes, exact commands, and explicit warm-page-cache state are saved. Fresh HOME means fresh configuration, not a cold page cache.
- `blood bench` `peak_rss_bytes` is excluded for the same inherited-high-water reason. Current RSS, external process RSS, and per-timed-iteration allocation counters are used instead.
- Blood benchmark calibration and warmup execute the benchmark function but are excluded from `stats.total_iters`; checksum analysis and the inspected Blood source are preserved in `evidence/phase0/microbenchmarks.json` and `evidence/phase0/logs/bencher-source.log`.
- Exact versions, URLs, hashes, commands, raw runs, summaries, and the historical/current evidence distinction are indexed in `evidence/phase0/README.md`.

## Phase 0 verification evidence

- `blood check` and `blood lint` pass; lint reports only third-party dependency advice and no local warnings. `blood test --timeout 20`: **51 passed, 0 failed**. `blood test --release --timeout 20`: **51 passed, 0 failed**, all 51 executed. Two arbitrary-input frame property suites each ran 500 cases.
- Focused release PTY tests passed **10/10 repeated runs**, including normal SIGTERM status and hostile SIGTERM-ignore/SIGKILL behavior.
- Full-duplex process streaming, real process-group abort with a delayed-grandchild marker, timeout, explicit `BrokenPipe`, and 1,000,000-byte stdout plus stderr draining: `core/process/process_tests.blood`.
- Differential frames, exact bracketed paste, resize, Unicode, long lines, 1x1/2x1 tiny terminals, bounded 400-row transcript rendering, and emitted-ANSI sanitization: `app/ui/ui_tests.blood`. This is not a virtualization claim.
- Real curl SSE streaming before completion, cancellation, split UTF-8/events/tool-call fragments, cwd-independent embedded fixtures, and real curl exit-code preservation: `core/provider/provider_tests.blood`.
- Frame truncation, corruption, oversize, arbitrary-input properties, and CBOR: `frame/`.
- Memory and real-disk tail recovery, every truncation boundary, mid-log corruption refusal, snapshots, tail-only reads, and duplicate sequences: `core/session/session_tests.blood`.
- Real Blood sidecar packages, persistent calls, malformed/oversized/truncated frames, distinct `UnexpectedEof` versus `TimedOut`, unexpected exit, stuck-plugin abort, a slow-drip total-deadline regression, and 30-run transport comparison: `core/extension/`, `tests/sidecar_integration.sh`, `evidence/phase0/sidecar.json`.
- Optimized 30-run comparative benchmark: `evidence/phase0/summary.json`, current `raw-*.jsonl`, `run-metadata.json`, and `preflight.json`.
- Microbenchmarks, binary hash/size, source size, and test logs: `evidence/phase0/` as indexed in its `README.md`.

Phase 1 may start from this recorded baseline. Its first size task is to replace or remove spike-only scaffolding while adding the deterministic core, one real provider plus fake, native read-file round trip, hosted TUI, and `ask --json`.

# Phase 1 decision record

## Delivered architecture

- `core/agent/` is the single deterministic event machine. `core/provider/` owns live curl and raw-fake sessions but shares SSE/JSON/tool assembly; `core/tools/read_file.blood` is the first native tool. `app/ask.blood` and `app/ui/` are thin adapters over the same `AgentEvent` schema.
- The hosted TUI uses `tui.run`, not a second event loop. A scoped worker owns each `Agent`/`ProviderSession`; channels carry commands and the original agent events, and `WakeChannel` coalesces redraw wakeups. Input and event channels are closed before worker join. Caret-only keys redraw, Esc/Ctrl-C cancel while busy, and Ctrl-C quits while idle.
- `VList.visible_range` declares only the visible window plus overscan. Wrapped heights use Blood's Unicode wrapping policy and are recomputed on resize. The transcript retains at most 2,048 logical rows; rendered copies are not retained. Model/tool/file text uses `text_untrusted`. The input has a three-row interior, synchronized caret scrolling, multiline paste, history, and static warm-frame status text.
- Direct `terminal`/`ui.tokens` dependencies replace the redundant transitive grant. The composition root explicitly provides `HostSys`, `TermWakeCtlSys`, `TermWakeSys`, and `PoolTasks`; `ffi: Ffi {}` declares no project C symbols and no broad libc allowlist was added.
- Phase 0 session, sidecar, process-helper, frame-test, and demo-UI scaffolding is pruned from the active tree but remains in commit `5796abe`. Phase 2 restores production sessions/tools; Phase 3 restores the sidecar transport and catalog. The unsupported aggregate `validation.json` and production-subtotal LOC report were removed; `bench/gates.sh` and `bench/reference_loc.py` are the committed producers for the retained gate/reference reports.

## Phase 1 gates

| Metric | Result | Status |
|---|---:|---|
| Debug / release tests | 35/35 and 35/35; all release tests executed | Pass |
| Source code including tests/tools | **3,424 / 3,500 lines** | Pass; 76 lines headroom |
| Optimized binary | 1,330,576 bytes | Pass; ≤ 2 MiB |
| `--version` median / p95 | 1.168210 / 1.323606 ms | Pass; R1 0.804658 / 0.967730 ms, so slower |
| `--help` median / p95 | 1.219157 / 1.413918 ms | Pass; R1 0.844594 / 0.979838 ms, so slower |
| Fresh-HOME `--version` median / p95 | 1.169220 / 1.481677 ms | Pass; warm page cache, not cold cache |
| Maximum startup-section RSS | 2,512 KiB | Pass; ≤ 4,096 KiB |
| First frame median / p95 | 51.710 / 54.796 µs; 84 allocations, 279,368 heap bytes | Baseline recorded; optimize in Phase 5 |
| Warm virtual frame median / p95 | 26.567 / 26.808 µs; 0 allocations/copies | Baseline recorded; real alternating visible content |
| Input update plus frame median / p95 | 4.604 / 4.762 µs; 0 allocations/copies | Baseline recorded; excludes terminal/provider waits |
| Built-binary integration | Live ask round trip; fake and live PTY flows; five additional repeats | Pass |

The complete distributions, raw runs, binary hash, commands, and limitations are indexed in `evidence/phase1/README.md`. HarneSSS beat the other acquired references on version/help but remained slower than R1; no fastest claim is made.

## Phase 1 explicit limits (historical)

These bullets describe the Phase 1 commit, not the current tree. The credential, actual-cwd, and parent-symlink items were addressed by the Phase 2 checkpoint recorded below; the other items remain forward requirements.

- At Phase 1, the provider API key appeared in curl argv and could be visible in `ps`. Phase 2 must move credentials out of argv and add secret redaction before release.
- At Phase 1, `status --json` was still a stub. Durable sessions, workspace trust, permissions, the second provider, and side files were Phase 2 requirements, not existing features.
- At Phase 1, `read_file` rejected lexical escapes and a final-component symlink, but Blood's `ReadNonBlockNoFollow` still traversed symlinked parent directories. Absolute `PWD` was accepted as a workspace hint, not verified as the process cwd.
- Blood TLS/cryptography remains unaudited and unused. The external curl stack still requires Phase 5 review.
- Only Linux x86-64-v3 was built and tested. No macOS/Windows claim is made.
- A logical row is capped at 65,535 cells to match the view's `u16` height domain; taller content is clipped rather than desynchronizing scroll geometry. Phase 4 must chunk such rows if full visibility is required.
- Session restore must revalidate snapshot prefixes and sequence continuity; sidecar restore must validate magic before length reads and reset buffers after mid-frame errors. These pruned-spike findings remain Phase 2/3 acceptance items.

# Phase 2 credential/workspace checkpoint

This increment is verified and committed separately; it does **not** complete Phase 2.

## Decisions and delivered behavior

- **Credentials:** `app/credentials.blood` validates environment/header input and writes a single-line authorization header with `std.sys.AtomicFile`, setting mode 0600 before atomic commit. `ProviderConfig` stores `auth_file`, not an API key. Curl receives `--header @<protected-file>` and `--data-binary @-`; the provider writes the JSON body to child stdin and closes it. Neither secrets nor request bodies remain in curl argv.
- **Workspace root:** the app adapters use `std.sys.cwd()` with `std.sys.FsSys`. Integration tests intentionally set `PWD=/not-the-workspace` while using a different real cwd, proving the hint is not trusted.
- **Path handling:** `read_file` performs lexical checks, resolves root and candidate, repeats the escape check after resolution, and uses a bounded final-component no-follow read. Internal symlinks work; tested parent and final-component escapes are denied.
- **Remaining race:** resolve-then-open is not race-free against concurrent path replacement. Phase 5 must use a component-wise descriptor walk with no-follow opens beneath a workspace descriptor and a least-privilege FFI boundary. This checkpoint is not claimed as a complete sandbox.

## Checkpoint evidence

| Metric | Result | Status |
|---|---:|---|
| Debug / release tests | 37/37 and 37/37; release executed all 37 | Pass |
| Source code including tests/tools | **3,563 code lines**, 3,909 total lines, 35 files | Below the 5,000 Phase 2 ceiling; final count pending |
| Optimized binary | 1,384,808 bytes; SHA-256 `16de2f7b3d8092fd9f4452e3263d85237f0e9de500515322dc3ce9b9bddb80bf` | Pass; hash/size independently matched |
| `--version` median / p95 | 1.177449 / 1.314586 ms | Pass; R1 0.768537 / 1.031619 ms, so slower |
| `--help` median / p95 | 1.202135 / 1.466152 ms | Pass; R1 0.883522 / 1.128978 ms, so slower |
| Fresh-HOME `--version` median / p95 | 1.173083 / 1.471805 ms | Pass; warm page cache, not cold cache; R1 0.803887 / 0.946389 ms |
| Maximum startup-section RSS | 2,628 KiB | Pass; ≤ 4,096 KiB |
| Built-binary integration | Fake/live ask round trips and fake/live PTY flows; descendant cmdline and header-mode checks | Pass |

`bench/gates.sh evidence/phase2` passed check, lint, both test modes, optimized build, and both integration drivers. HarneSSS remained faster than the other acquired references on equivalent version/help commands but slower than R1; no fastest claim is made. Full artifacts and reproduction commands are indexed in `evidence/phase2/README.md`.

Durable sessions, Anthropic, list/edit/write/shell tools, the unified permission layer, complete secret redaction, XDG/project configuration, and recovery verification remain Phase 2 work.

## Phase 2 size re-baseline

The durable-session increment adds checked append/recovery, snapshot boundary and optional full-prefix validation, bounded tail and side-file reads, persisted provider/agent state, uncertain-operation reporting, frame restoration, and seeded arbitrary-input tests. Its reviewed draft passes 32/32 focused tests and brings the tree to **4,829 code lines**, leaving only 171 lines beneath the provisional 5,000 ceiling before Anthropic, coding tools, permissions, configuration, and recovery integration. The measurement is saved in `evidence/phase2/session/loc-draft.json`.

The Phase 2 ceiling is therefore transparently re-baselined to **6,500 code lines including tests and development tools**. This is a recorded decision under the gate policy above, not a change to the counting method or an exclusion of tests. Phase 3 (8,000), Phase 4 (11,000), and release (13,000) ceilings are unchanged. Recovery, corruption, permission, and provider contract evidence will not be deleted to fit the obsolete provisional number.

## Phase 2 durable-session increment

- **Storage:** sequenced checked records enforce continuity while holding an exclusive lock. Inspection, append, truncation, and resume use locked descriptors. Exclusive writers use a second same-inode descriptor opened with `O_APPEND` when the lock is acquired. Shared locks are read-only and never create missing logs. Recovery truncates only an invalid tail, refuses sequence discontinuities and later-valid-frame corruption, and refuses to zero a foreign bad-magic file.
- **Snapshots:** versioned headers store offset, sequence, boundary-frame length, and prefix CRC32C. Default resume re-decodes only the boundary plus a bounded tail. Explicit full-prefix verification reuses that prefix for boundary validation and reports exact bytes read. Legal boundary frames up to the frame format maximum remain resumable.
- **Side files:** blobs are written, synced, and verified under a temporary name, then published with an atomic no-replace hard link before their references are appended. Same-payload retry is idempotent; different or partial content is never overwritten. Automatic names use fixed-width log-scoped components. Large tool outputs can therefore be referenced without replaying them into the log.
- **Agent state:** provider messages, call identities, per-request turns, and a monotonic provider-turn identity are persisted. Format version 1 remains unchanged; when an older payload lacks `provider_turn`, it is inferred from completed assistant responses and any active/interrupted turn. Resume discards uncommitted partial text and reports pending/interrupted work as uncertain. Follow-up consumes the active session, records interruption, and starts a fresh per-request budget without resetting provider identity.
- **Review:** two independent read-only reviews completed. The first review's read-only-lock, boundary-cap, locked-inode, side-collision, foreign-file, accounting, unlock, test-strength, race-coverage, benchmark-coverage, and follow-up findings were addressed. The follow-up verified those fixes and its residual crash-retry, append-semantics, and schema-compatibility findings were also addressed with regressions.

Final increment gates: **71/71 debug and 71/71 release tests**, plus five additional uncached release passes of the real two-writer host race. Full check/lint/build/ask/PTY gates pass. Current size is **5,364 code lines** (1,136 below the re-baselined ceiling). Binary size is **1,535,080 bytes**, SHA-256 `017a29f5c234aa189f432e8cd8bb245868b5c7fee210747bf1b6b05e1a5822f5`.

Optimized 30-run resume p95 values are **9.356 µs** small tail, **12.410 µs** for a 4,313,088-byte log with one tail record, **90.649 µs** with a 65,557-byte side blob, and **27.666 µs** for explicit full-prefix verification. A second complete pass independently passed every gate with identical byte shapes. Tail rows read less than the snapshot prefix; the large row reads 2,106 bytes rather than replaying 4.3 MB. Startup remains within absolute gates but R1 remains faster: version 1.162882/1.602316 ms versus R1 0.766282/0.975841 ms; help 1.246678/1.414123 ms versus R1 0.816333/0.990455 ms. Maximum startup-section RSS is 2,688 KiB.

Authoritative artifacts and reproduction commands are in `evidence/phase2/session/README.md`. Production ask/TUI save/resume wiring, Anthropic, remaining tools, permissions, and configuration are still pending; this is not Phase 2 completion.

## Phase 2 dual-provider increment

- **Normalized streaming:** OpenAI-compatible Chat Completions and Anthropic Messages feed the same agent events and tool-call identity. Anthropic handles text blocks, tool-use blocks, incremental raw JSON input, nullable stop reasons, `end_turn`/`stop_sequence`, `tool_use`, and `max_tokens`. Empty object placeholders are replaced by the first input delta, content-block indexes are checked for sequence and active-block consistency, and completion requires `message_stop` with no active block so transport EOF cannot commit a partial response. OpenAI tool indexes must remain continuous across SSE events, enforcing the one-call limit across event boundaries.
- **Requests and credentials:** Anthropic requests use `/messages`, top-level `system`, `max_tokens`, raw object `input`, `input_schema`, and `tool_result`/`tool_use_id`. `HARNESS_PROVIDER` selects `openai` or `anthropic`; provider-specific base URL, model, and key variables remain out of argv. Protected single-line header files remain mode 0600, with `x-api-key` and `anthropic-version: 2023-06-01` for Anthropic.
- **Verification:** 80/80 debug and 80/80 release tests pass. Every-byte-boundary fake streams normalize identically across both wire formats. Real loopback curl tests and the built CLI/PTY integration cover both providers, raw request structure, authentication failure, truncation, cancellation, and credential argv protection. No external network or live credentials are used. Two attempted independent reviews produced no result after extended waits and were interrupted; no independent review completion is claimed.
- **Size and performance:** current size is **6,020 code lines**, 6,557 total lines, 41 files, leaving 480 lines beneath the 6,500 Phase 2 ceiling. The optimized binary is **1,568,488 bytes**, SHA-256 `544c3e3ad87cebd6e2be6ac5cdb4d3a796abd0b357d4a25e808c9fd3a99df760`. Version median/p95 is 1.181136/1.327186 ms versus R1 0.829303/1.078571 ms; help is 1.208505/1.423034 ms versus R1 0.878944/1.161094 ms. Maximum startup-section RSS is 2,704 KiB. Absolute gates pass; R1 remains faster and no fastest claim is made.

Authoritative artifacts and reproduction commands are in `evidence/phase2/anthropic/README.md`. Coding tools, unified permissions, configuration, production recovery, and Phase 2 final verification remain pending.

## Phase 2 tools/configuration size re-baseline

The verified dual-provider increment measured **6,020 code lines**, leaving 480 lines beneath the earlier 6,500 Phase 2 ceiling. The remaining required vertical slice contains deterministic list and structured write/edit tools, bounded pollable shell execution with process-group cancellation, one permission layer with explicit TUI/headless decisions, shared schemas for two providers, XDG/project configuration, secret redaction, production save/resume wiring, recovery equivalence, and their hostile-path/integration tests. Those requirements cannot be implemented and verified in 480 lines without deleting safety evidence or weakening the counting method.

The Phase 2 ceiling is therefore transparently re-baselined to **10,000 code lines including tests and development tools**, leaving 3,980 lines of headroom at the recorded starting point. This is a ceiling, not a target. The counting method is unchanged, no tests or recovery/corruption/permission evidence may be removed to fit it, and later phase ceilings remain unchanged unless separately re-baselined from measured evidence.

## Phase 2 file tools and permissions checkpoint

- **Shared actions:** one parser validates exact JSON arguments and resolves lexical plus post-resolve paths. Read/list inside the workspace need no approval; outside paths and every write require a per-action decision. Execution requires that decision and resolves the approved path again, with a rename-plus-symlink regression proving target swaps are refused.
- **File tools:** list output is sorted, JSON-escaped, and bounded with identical host/MemFs results. Write supports atomic create/overwrite and exactly-one `old_str` replacement, including overlap rejection, mode preservation, non-UTF-8 and size checks, and durable sibling publication. Write errors remain conservatively uncertain because a parent-directory sync can fail after rename.
- **Decision surfaces:** the agent records the assistant call and operation identity before approval. No decision executes nothing; approve/reject is idempotent; resume and follow-up close unfinished calls with explicit uncertain results. Headless emits exact permission NDJSON and exits 3 by default, while `--yes` is required for approval. The TUI shows the exact action and accepts `y`/`n` without allowing `/clear` to hide it.
- **Verification:** 95/95 debug and 95/95 release tests pass. Nineteen built-product loopback requests cover both providers, default denial, explicit headless approval, raw Anthropic write input, and PTY approve/reject with independent file checks.
- **Size and performance:** **6,994 code lines**, 7,598 total lines, 48 files, leaving 3,006 beneath the 10,000 Phase 2 ceiling. Binary: **1,643,880 bytes**, SHA-256 `3de63c2a5180c2057ce3ba7f1e1353af59c35c2fcf45763987377ac5fd96aba2`. Version median/p95 is 1.199114/1.408395 ms versus R1 0.801574/1.012049 ms; help is 1.224532/1.341073 ms versus R1 0.874434/0.991594 ms. Maximum startup RSS is 2,716 KiB. Absolute gates pass; R1 remains faster.

Evidence and reproduction commands are in `evidence/phase2/file-tools/README.md`. Shell execution, configuration/redaction, and production recovery remain pending.

## Phase 2 shell execution checkpoint

- **Decision:** shell is a native, explicitly approved action in the same parser/executor and shared provider schema as file tools. It uses a minimal `/usr/bin/env -i` environment, resolved/revalidated cwd, bounded streaming output, a deadline, and process-group abort. Arbitrary user commands are allowed only after approval; this is not a legacy-tool provider catalog.
- **Ownership:** the running child occupies a separate linear `Agent.shell` field. Nesting it in `ToolState` was rejected by the compiler and is not restored. `Agent.close` is mandatory on every production/test exit, and cancellation/resume/follow-up convert unfinished calls to explicit uncertain results without intentional replay.
- **Verification:** 105/105 debug and 105/105 release tests pass. Thirty-four built-product loopback requests cover both providers, headless denial/approval, raw Anthropic shell input, cwd/environment isolation, output order and limits, timeout, PTY decisions, and descendant cleanup.
- **Size and performance:** **8,047 code lines**, 8,728 total lines, 52 files, leaving 1,953 code lines beneath the 10,000 Phase 2 ceiling. Binary: **1,702,832 bytes**, SHA-256 `72cfb9d6c920ef0b4c8c5af21b0ad2afaf524c8118e35a3b599f285ca1d1fe80`. The full warm native read action, including tool work, measured 11.935 µs p95. Large-tail resume measured 12.111 µs p95 and read 2,106 bytes from a 4,313,088-byte log. Version median/p95 is 1.182043/1.324926 ms versus R1 0.760851/1.156984 ms; help is 1.264953/1.410529 ms versus R1 0.825773/1.103142 ms. Maximum startup RSS is 2,736 KiB. Absolute gates pass; R1 remains faster.

Evidence and reproduction commands are in `evidence/phase2/shell/README.md`. Configuration/redaction and production recovery remain pending.

## Phase 2 production session and redaction checkpoint

- **Decision:** headless sessions are opt-in through `--session NAME` and `--resume`, using XDG state and persisted format version 1. Initial state is snapshotted; later message deltas are batched at permission, tool-result, and terminal boundaries. This avoids per-token appends because every core append rescans the log under lock. The batching mitigates, but does not eliminate, that whole-log scan.
- **Recovery:** snapshot+tail open reconstructs deltas without provider or tool replay. Write/shell calls are persisted before approval can execute them. Default denial records a real rejection while preserving exit 3 and its original NDJSON shape. Tests prove terminal/tail resume and identical events, messages, and file effects for uninterrupted versus restored agents and for two copies of one snapshot.
- **Redaction:** actual header keys are stripped of any OpenAI `Bearer` scheme and redacted from NDJSON, messages, operations, snapshots, side payloads, and outgoing live-provider history. Curl runs under `env -i` with `--disable`; PTY checks inspect both argv and `/proc/*/environ` for key leakage.
- **Verification:** 110/110 debug and 110/110 release tests pass. Fifty-one built-product requests cover create/resume/follow-up edit, deterministic snapshot copies, denial recovery, traversal rejection, and redaction for both providers.
- **Size and performance:** **8,873 code lines**, 9,629 total lines, 56 files, leaving 1,127 code lines beneath the 10,000 Phase 2 ceiling. Binary: **1,839,384 bytes**, SHA-256 `53bc19bc8c18895b1c5112f101077ce4c0c4b6db29c21330b82fe89b481f10ed`. Full native read dispatch measured 9.054 µs p95; large-tail resume measured 14.457 µs p95 and read 2,106 bytes from 4,313,088 bytes. Version median/p95 is 1.143494/1.494825 ms versus R1 0.753078/0.984221 ms; maximum startup RSS is 2,796 KiB. Absolute gates pass; R1 remains faster.

Evidence and reproduction commands are in `evidence/phase2/session-production/README.md`. TUI persistence and XDG/project configuration files remain pending.

## Phase 2 TUI persistence checkpoint

- **Decision:** the TUI worker owns one continuous agent after the first submission. Later inputs use `Agent.follow_up`, and quit/channel/error paths explicitly close the live agent. Scoped-fork values are borrowed into the job and cloned inside it. `--session` and `--resume` share the headless store; event flushing precedes emission and TUI-bound text is redacted.
- **Verification:** 110/110 debug and 110/110 release tests pass. Fifty-nine built-product requests prove continuous PTY follow-ups, later-process resume, redaction, and all prior provider/tool/cancellation behavior. Uninterrupted and restored core agents also have identical events, messages, and file effects.
- **Size and performance:** **9,046 code lines**, 9,810 total lines, 56 files, leaving 954 code lines beneath the Phase 2 ceiling. Binary: **1,848,328 bytes**, SHA-256 `ce66319f44dd8d192c4405f1b0cf3a70d9adab1d4750abd0511bd9d496f8030c`. Dispatch p95 is 16.185 µs; large-tail resume p95 is 15.532 µs with 2,106 bytes read from 4,313,088 bytes. Version median/p95 is 1.163520/1.372862 ms versus R1 0.788560/0.972082 ms; maximum startup RSS is 2,704 KiB. Absolute gates pass; R1 remains faster.

Evidence and reproduction commands are in `evidence/phase2/tui-session/README.md`. XDG/project configuration files and final Phase 2 verification remain pending.

## Phase 2 configuration, compaction, and final verification

- **Configuration:** defaults → mode-0600 user JSON → restricted project JSON → environment. Project files allow only model and downward-only turn/timeout limits; privileged or unknown keys and symlinks are refused. Provider switches clear the old provider's URL/model/key. The 4,096-byte key boundary is tested, and current configured turn budgets apply on resume without changing format version 1.
- **Compaction:** only the redacted provider-bound copy is compacted. Completed older user turns are summarized above a 64 KiB context target; active tool pairs are not cut. Tool results over 16 KiB become call/length/CRC references. Agent messages, snapshots, and durable side payloads remain complete. A built-binary 65,536-byte read proves full visible/durable content but a sub-512-byte provider reference.
- **Hostile input:** malicious project configuration and file/tool output containing fake tool calls and approval instructions cannot self-approve or redirect writes. An independent read-only audit reviewed every Phase 2 bullet; its explicit malicious-file/tool-output test gap was added before this final run.
- **Verification:** 116/116 debug and 116/116 release tests pass. Twenty-eight built-product checks and 72/72 expected requests cover both providers, configuration, permissions, fixture edit/test/resume/follow-up, recovery, redaction, compaction, and PTY behavior.
- **Size and performance:** **9,713 code lines**, 10,518 total lines, 58 files, leaving 287 beneath the Phase 2 ceiling. Binary: **1,881,736 bytes**, SHA-256 `dc240d60e8c0eb22d708fd9d57436582314e0743d68cf40f33c2e4eddaed743a`. Dispatch p95 is 11.781 µs; large-tail resume p95 is 15.463 µs with 2,106 bytes read from 4,313,088 bytes. Version median/p95 is 1.218286/1.437427 ms versus R1 0.810915/0.977731 ms; maximum startup-section RSS is 2,756 KiB. Absolute gates pass; R1 remains faster and no fastest-overall claim is made.

Authoritative artifacts and reproduction commands are in `evidence/phase2/final/README.md`. Phase 2 is complete; sidecars, versioned extensions/catalog, installer profiles, and curated backends are Phase 3 work. Only Linux x86-64-v3 was tested. No platform credential-store backend, crash-report surface, audited Blood TLS, or descriptor-walk hardening is claimed.

## Phase 3 size re-baseline

The verified Phase 2 tree already measures **9,713 code lines**, so the provisional Phase 3 ceiling of 8,000 and later 11,000/13,000 ceilings are obsolete before extension work begins. The remaining measured vertical slices are the restored transport and hostile tests, versioned wire/manifest/lock contracts, resident lifecycle and restart tests, backend conformance/benchmarks, web fake-provider coverage, installer profiles/rollback matrix, TUI/ACP/skills surfaces, and final hardening/clean-room evidence. Implementing those requirements beneath the old numbers would require deleting safety evidence or changing the counting method.

The ceilings are therefore transparently re-baselined to **17,000 code lines for Phase 3**, **22,000 for Phase 4**, and **26,000 for release**, including tests and development tools. These are ceilings, not targets, and will be reviewed from measured drafts at each phase boundary. `evidence/phase3/loc-start.json` preserves the starting count and method. The freshly reproduced reference report in `evidence/phase3/reference-loc-start.json` remains 1,757,566 R3, 2,069,035 R1, and 7,009,747 R2 all-tracked code lines; no production-only ratio is inferred from those vendor-inclusive totals.

## Phase 3 transport and protocol checkpoint

- **Transport:** the reviewed persistent sidecar is restored with bounded receive and header magic/version validation before length reads. API version 1 adds strict request/response JSON, handshake ID 0, call-ID matching, capability negotiation, lazy resident clients, abort-on-failure, and later-call restart. A capability-free `harness.extension` package lets the official Blood echo binary depend on protocol without inheriting core `.Process`/`.Fs`; the plugin itself has only `.Stdio`.
- **Verification:** 132/132 debug and 132/132 release tests pass, plus the actual Blood-plugin driver and all previous integration suites. Thirty benchmark runs verify every payload and persistent PID. Sidecar median/p95 is 14.108/15.467 µs against the 5 ms gate; the equivalent full local frame+protocol control median is 1.494 µs, so hot paths remain in process.
- **Size and startup:** **10,821 code lines**. App binary **1,882,504 bytes**, SHA-256 `91b6e3be89d0154c0b2d8360a50b7e181397a8b8441d97726397eb721792cdc1`. Version median/p95 is 1.187/1.364 ms versus R1 0.781/0.950 ms; maximum startup-section RSS is 2,744 KiB. Absolute gates pass; R1 remains faster.

Evidence and reproduction commands are in `evidence/phase3/transport/README.md`. App-level backoff, manifests/lockfile/lifecycle, backend conformance, and installer profiles remain Phase 3 work.

## Phase 3 manifest and resident-manager checkpoint

- **Contracts:** manifests now carry identity/version/API/entry/capabilities/permissions/exact dependency pins/SHA-256 and a real JSON schema object. Credential-like schema keys and defaults are rejected. Immutable per-version directories and atomic 0600 locks make updates rollback-safe; identical reinstall preserves inode identity. Project trust, dependency protection, read-only doctor, and hash-verified execution are tested through the built CLI and the actual Blood plugin.
- **Resident lifecycle:** app-level restart backoff is exponential and capped at 250 ms outside the I/O deadline. Fake-clock evidence proves delay, reset, and cap behavior. Runtime requires enabled, trusted, hash-matching entries.
- **Verification:** 138/138 debug and 138/138 release tests plus 11 extension CLI checks pass. **11,716 code lines**. App binary **2,083,232 bytes**, SHA-256 `13b49ad074aa35574fb9237d05b636b841bdaa0f7aa44552b4b970c66d7b26c2`, only 13,920 bytes below the 2 MiB gate. Version median/p95 is 1.213/1.459 ms versus R1 0.801/0.982 ms; maximum startup-section RSS is 2,732 KiB. All absolute gates pass; R1 remains faster.
- **Next size decision:** optional management will move out of the core binary rather than raising the binary budget or removing safety evidence.

Evidence and reproduction commands are in `evidence/phase3/manager/README.md`.

## Phase 3 optional-manager modularization

- **Decision:** keep one manager implementation but give core and manager separate reachability roots. Core forwards `harness extension` to the sibling `harness-manager`; direct manager invocation shares the same command, output, and exit statuses. This removes optional manager code from core without raising the 2 MiB budget or duplicating logic.
- **Verification:** 138/138 debug and 138/138 release tests plus 11 extension CLI checks pass, including direct/delegate equivalence, missing-manager failure, and actual Blood-plugin execution. Core is **1,886,728 bytes** (196,504 bytes smaller, 210,424 bytes of headroom), SHA-256 `34260257295a7a31c0ab3f2d37e563876865d5329f40e835444a6306b5569bb0`; optional manager is **739,856 bytes**, SHA-256 `274cf9da708164cb2f5e0bfa05e6d5a79758bd120af15a1ba03df4d72306d413`. LOC is **11,776 code lines**.
- **Startup:** version median/p95 is 1.218256/1.309960 ms versus R1 0.839840/1.004623 ms; maximum startup-section RSS is 2,744 KiB. All absolute gates pass; R1 remains faster.

Evidence and reproduction commands are in `evidence/phase3/modular/README.md`.

## Phase 3 shared search backends and native modularization

- **Contract:** native and `ripgrep` emit canonical sorted `path,line,column,text` records with shared output/collection limits and public error categories. Forty-nine cases through each root cover literals, regexes, empty matches over ASCII and multibyte text, local/global ignores, per-line UTF-8 filtering, exact output boundaries, raw-JSON overhead, unreadable files, permissions, invalid input, and deadlines. Forty-five require identical results. Four intentional non-equality cases are pinned: PCRE-only budget exhaustion, ambiguous-alternation budget refusal, plain non-matching ambiguous paths, and ignored ambiguous paths. Native never converts budget exhaustion into successful partial output.
- **Ambiguous paths:** native rejects an invalid filename during enumeration before ignore/content filtering. The `rg` adapter validates every path in `begin`/`end`/`match`, but raw probes prove `rg` emits no path messages for ordinary or binary non-matching files. Native therefore fails closed while `rg` can return valid-file results; matching ambiguous paths exit 2 on both, and no successful JSON contains an ambiguous path. This conservative divergence is explicit rather than claimed parity.
- **Engines and delegation:** a forwarding `Fs` layer overrides only `list` with `list_lossless`. PCRE is primary; linear fallback is limited to greedy, non-alternating patterns without anchors or escapes, while all other budget refusals and PCRE-compile gaps fail explicitly. Core validates before spawn, resolves/stats the delegate and execute bits, recomputes the deadline, bounds both output streams, and validates successful canonical JSON including sorting and the truncation invariant. Exact marker value `HARNESS_NATIVE_DELEGATING=1` prevents recursion; text-mode and non-zero delegate streams are bounded but trusted.
- **Performance and default:** all 360 timed executions parsed and verified JSON, with expected 8/8/0 matches and 90/90 cross-path comparisons. Native leads all three direct medians; `rg` ratios to fastest are 1.057425 literal-rare, 1.005014 regex-rare, and 1.057971 literal-absent, so the direct 10% gate passes. Core-delegated native is 20.02–23.35% behind delegated `rg`, and `delegated_within_10_percent=false` remains visible as the measured preflight/capture/validation cost. `rg` remains the provisional production default; no universal fastest claim is made.
- **Modularity:** core keeps the small `rg` adapter and delegates explicit native calls to sibling `harness-native`. The optional native root links the Blood backend in process and shares `app_main` for non-search commands. Core stays below 2 MiB without duplicating the app or raising the budget. `HARNESS_NATIVE` overrides delegation; `rg` and direct-native execution never require it.
- **Verification:** clean full gate passes with 138/138 debug, 138/138 release, all previous integrations, 49/49 search cases through each root, and 20/20 modular checks. Three read-only review passes by an independent child agent ended with no blockers; the reviewer did not execute tests. LOC is **13,332 code lines** (3,668 below the Phase 3 ceiling). Core is **1,984,904 bytes** (112,248 bytes of headroom), SHA-256 `557090bafdeee38acf76f41679a22f95370cd1fe7bd15eabab1ee791a6ebdf36`; manager is **739,856 bytes**, SHA-256 `274cf9da708164cb2f5e0bfa05e6d5a79758bd120af15a1ba03df4d72306d413`; optional native is **3,046,784 bytes**, SHA-256 `00f39ae2299037c3486dbbd966eefde85017e65949c6c34f906ad50838ddada5`. Version median/p95 is 1.266468/1.376431 ms versus R1 0.788376/0.933184 ms; help is 1.217468/1.487405 ms versus R1 0.846393/1.016503 ms; maximum startup-section RSS is 2,804 KiB. Absolute gates pass; R1 remains faster.
- **Boundary:** mmap narrows path-replacement races by opening and mapping one descriptor, but concurrent truncation can still raise `SIGBUS`. Component-wise descriptor-walk and concurrent-writer hardening remain Phase 5 requirements; this increment is not claimed as a complete sandbox.

Evidence and reproduction commands are in `evidence/phase3/search/README.md`.

## Phase 3 extension lifecycle and bounded transport checkpoint

- **Active-call interlock:** mutations take a stable mode-0600 `guard.lock` exclusively; calls hold it shared from lock/entry validation through resident cleanup. The guard is not the atomically renamed `lock.json`. Real installed-plugin tests prove disable and remove wait in `flock` during an active call and take effect afterward. A same-process probe proves `Resident.abort` releases the guard before process exit. Consecutive post-handshake timeouts now retain exponential backoff until a complete call succeeds.
- **Bounded sends:** a plugin that answers handshake and stops reading previously could wedge `write_all` while holding the guard. Blood 0.0.19 has no per-write `IoChild` deadline, its command timeout is spawn-anchored, and `with_timeout` cannot capture the linear child. The accepted design uses monotonic nonblocking `write_some` retries, checked offsets, bounded sleeps, zero-time stdout draining, POSIX whole-frame retries through 512 bytes, and stream-fatal abort on every send failure. No resident lifetime timeout or scheduler dependency was added. Large and small full-pipe regressions pass.
- **Verification:** clean full gate passes with **141/141 debug**, **141/141 release**, **13 extension CLI checks**, all previous integrations, 49/49 search cases through each root, 20/20 modular checks, and all 360 output-verified search executions with 90/90 comparisons. Two independent read-only review passes ended with no blockers; command evidence is authoritative. LOC is **13,740 code lines** (3,260 below the Phase 3 ceiling). Core remains **1,984,904 bytes**, SHA-256 `557090bafdeee38acf76f41679a22f95370cd1fe7bd15eabab1ee791a6ebdf36`; manager is **733,368 bytes**, SHA-256 `ee2bc31bde359969d21c49a7cf942474b10a19d84a71ac6e4b4f5465f847caaf`; optional native is **3,046,784 bytes**, SHA-256 `00f39ae2299037c3486dbbd966eefde85017e65949c6c34f906ad50838ddada5`.
- **Performance:** version median/p95 is **1.166801/1.340390 ms** versus R1 **0.793762/0.927552 ms**; help is **1.266571/1.443268 ms** versus R1 **0.859934/1.014074 ms**. Maximum startup-section RSS is **2,812 KiB**. Sidecar p95 is **16,276.465 ns**, native dispatch p95 **15,697 ns**, and snapshot/tail resume p95 at most **120,247 ns** on the measured fixtures. All absolute gates pass; R1 remains faster and no fastest claim is made.
- **Boundaries:** send and receive have separate full timeout budgets; retry overshoot is bounded by one iteration plus 1 ms. Zero-time draining does not guarantee stderr drainage. The waiter proof currently targets Linux x86-64 and live `/proc` descendants. Production CLI calls still create/abort one resident per invocation; a long-lived production resident cache remains Phase 4 work. File discovery, remaining catalog backends, web search, installer profiles/rollback/doctor, and later hardening are still incomplete.

Evidence and reproduction commands are in `evidence/phase3/lifecycle/README.md`.

## Phase 3 native and fd file discovery

- **Contract and default:** `harness find` emits canonical sorted, confined UTF-8 `path,kind` records with explicit permission, limit/depth/case/type/hidden/ignore controls, a 1 MiB public output cap, and 64 MiB collection/raw caps. Native `RawWalk` and classic `fd` share request and output validation. Native is the default because it had the fastest direct and delegated median on all seven measured fixtures; `fd` remains selectable. The classic adapter explicitly requires `fd` 10.5.2 and GNU `stat` 9.12, and passes patterns through `--and` plus `--search-path` to prevent option injection.
- **Portable patterns and Unicode:** shared validation rejects malformed/ambiguous ranges, every opening `[` inside class content, non-backslash class escapes, excessive brace expansion (16 groups/depth 8/7 commas/512 bytes), negative lookaround, negated properties, and regex `R`, whose CR/LF semantics were proven different. Allowed regex flags are `i,m,s,U,u,x,-`. Fixed strings use Unicode simple folding; smart case excludes all 31 titlecase codepoints. Host-byte glob atoms and ASCII-folded insensitive globs are pinned as measured, not misdescribed as Unicode-scalar behavior. The direct fixed-string sweep covers 4,526 Python-15.1 cased codepoints and 9,052 comparisons with zero mismatches; later Unicode versions and exhaustive regex folding remain explicit residual risks.
- **Delegation:** core preflights the helper, enforces the remaining process deadline and bounded capture, and validates successful canonical JSON including ordering, confinement, kinds, unique paths, and truncation. Exact `HARNESS_FIND_DELEGATING=1` refuses recursion. Real resolved paths containing spaces work; real resolved paths containing `=` are refused before spawn because `env` otherwise treats them as assignments. Direct native deadlines are cooperative between walk steps. Canonical JSON is the automation boundary; human text is not round-trippable for newline-containing names, and text/nonzero delegate streams are bounded but not JSON-validated.
- **Verification:** the final clean gate passes **146/146 debug**, **146/146 release**, all previous integrations, preserved search gates, **121/121 find stress-conformance cases**, **65/65 modular/hostile-delegate checks**, and **840 output-verified find executions** with **210/210 comparisons**. Coverage includes independent expectations, global/parent ignores, Unicode/titlecase/multi-character folding, non-UTF-8 paths, symlinks, special files, unreadable directories, exact 1 MiB and one-byte-over outputs, 64 MiB stress, real CR/LF fixtures, and deadlines. Three read-only review turns ended with no new blockers; command evidence is authoritative and the reviewer did not execute the tests.
- **Performance:** delegated native medians are **4.520187–8.491397 ms** across the seven workloads versus **17.356665–37.719936 ms** for delegated fd; native also wins every direct comparison. Version median/p95 is **1.242881/1.532153 ms** versus R1 **0.820002/0.975520 ms**; help is **1.241322/1.594297 ms** versus R1 **0.846842/1.130357 ms**. Maximum startup-section RSS is **2,868 KiB**. Sidecar p95 is **16,289.464 ns**, native dispatch p95 **16,807 ns**, and resume p95 at most **98,064 ns**. All absolute gates pass; R1 remains faster on startup and no overall fastest claim is made.
- **Size and identity:** LOC is **15,604 code lines** (**1,396 below** the Phase 3 ceiling). Core is **2,022,792 bytes** (**74,360 bytes of headroom**), SHA-256 `d66082fc03971412086bb1503475ad47a6b4bbb03672e2d152672e57351773ef`; `harness-find` is **1,170,544 bytes**, SHA-256 `09fadd107e313b9ace483a6328a20f7a9a82820a12e0d1a91c93f7df85ef6d42`; `harness-find-fd` is **489,808 bytes**, SHA-256 `03da73ec2d0294e217732f3ac23966d963556d1e60216531709ab13b5fa8c34a`. Manager and native-root identities are recorded with all five hashes in the evidence directory.

Evidence and reproduction commands are in `evidence/phase3/find/README.md`.

## Phase 3 remaining-catalog size review

The verified file-discovery tree measures **15,604 code lines**, leaving only **1,396** beneath the 17,000 Phase 3 ceiling (`evidence/phase3/find/loc.json`). The remaining required work includes native/classic JSON, fuzzy and diff adapters with independent conformance and benchmarks, fake-provider web search with network permission, production plugin-surface integration, and the installer profile/backend/offline/hash/denied-write/spaces/unattended/idempotence/rollback/doctor matrix. Those requirements and their hostile-path evidence cannot be implemented and verified in 1,396 lines without deleting safety evidence or weakening the counting method.

The Phase 3 ceiling is therefore transparently re-baselined to **20,000 code lines including tests and development tools**, leaving 4,396 lines at this recorded starting point. This is a ceiling, not a target. The counting method is unchanged, no tests or safety evidence may be removed to fit it, and the **22,000 Phase 4** and **26,000 release** ceilings remain unchanged unless separately re-baselined from measured evidence at those boundaries.

## Phase 3 JSON backend contract decision

- **Portable input:** JSON is read from one regular file confined to the absolute workspace, with final-component symlink refusal and no-follow reading, a 1 MiB input ceiling, UTF-8 validation, and at most 128 nested containers. Object keys must be unique at every depth, numbers are capped at 4,096 bytes and 128 total digits, and every unpaired UTF-16 surrogate escape is rejected before either parser can replace it with U+FFFD; valid high+low pairs remain supported. Parsed strings and keys are checked again for surrogate codepoints. This is a fail-closed interchange subset, not a claim that either parser accepts every RFC JSON document.
- **Numbers:** exponent notation is rejected. Integers retain their exact source digits. Plain decimal notation is accepted only when its source spelling is stable in the pinned `jq` 1.8.2 backend: a nonzero integer part is stable; a zero integer part requires a nonzero fractional digit within the first six fractional places, or an all-zero fraction of at most six places. Thus common decimals such as `1.2300` and `0.000001` round-trip, while `1e2`, `0.0000001`, and `0.0000000` are rejected instead of silently changing bytes. Both backends run the same validator before query/format. The jq leaf also verifies `jq-1.8.2` at runtime and byte-compares its raw output with the native `render_json(apply_json_filter(...))` result, so a runtime normalization difference fails closed rather than becoming silent success.
- **Canonical output:** objects are recursively sorted by key bytes, strings use the shared JSON escaping behavior with the measured `jq` DEL normalization (`U+007F` → `\\u007f`), numbers retain the validated source spelling, and successful stdout is exactly one compact JSON value plus LF, capped at 1 MiB including LF. Duplicate-key collapsing and `jq` number normalization are therefore outside the portable contract rather than hidden by a claim of equivalence. `valid_json_encoding` checks canonical form; the independent conformance oracle and the jq leaf's native-reference comparison check value/bytes as well.
- **Query subset:** `--filter` is optional and defaults to `.`. It accepts only `.`, dot-separated ASCII identifiers (`[A-Za-z_][A-Za-z0-9_]*`), nonnegative decimal array indexes in brackets up to `u64::MAX`, and chains such as `.users[0].name`, with at most 64 segments and 4,096 bytes. No arbitrary jq program, wildcard, recursion, negative index, or quoted/escaped field syntax is exposed. Missing object fields and out-of-range array indexes produce `null`; indexing a scalar or using the wrong container kind is an invalid-input error; null propagates through remaining path segments, matching the pinned jq path behavior.
- **Deployment:** the core has only a small forwarding root to the fixed sibling `harness-json` dispatcher, protecting the 2 MiB core boundary. The dispatcher runs native in process by default and delegates `jq` or an explicit native override to `harness-json-jq` or the configured executable; override paths are trusted administrator choices, not a sandbox. Delegate stdout/stderr is raw-byte captured with an 8 MiB per-stream bound and canonical-validated on success; every nonzero delegate exit is converted to the harness error envelope and its streams are suppressed, including secrets and terminal escapes. The fixed `jq` adapter receives the exact validated byte snapshot over stdin, avoiding a validate-then-reread pathname race, and uses chunked writes plus raw polling rather than the standard library's larger default capture. Core and delegate hops use scrubbed environments, propagating only the JSON override/recursion controls. Overrides are `HARNESS_JSON_NATIVE` and `HARNESS_JSON_JQ`; exact `HARNESS_JSON_DELEGATING=1` refuses recursion and `HARNESS_JSON_CORE=1` guards the core hop. `--yes` is required, errors use denied=3/timeout=4/invalid=2/other=1, and `--json` selects the kind-only machine-readable error envelope (including usage errors); custom internal sentences are not emitted as untrusted diagnostics. The stable pairs are **2/`Invalid argument`**, **3/`Permission denied`**, **4/`Operation timed out`**, and **1/`I/O error`**; arbitrary delegate statuses such as 7 normalize to 1 rather than leaking a new public category. Only an actual `IoKind.TimedOut` or an explicit deadline check selects 4. Pipe EOF visible just before `waitpid` remains under the same polling deadline, and write-side `BrokenPipe` closes stdin and reaps the child's real status so an early exit cannot nondeterministically become a generic I/O error. The polled status is authoritative; consuming `close_exit` must return the same cached status or the adapter fails closed with exit 2. Direct and delegated conformance, hostile delegates, output boundaries, repeated early-exit/reap regressions, and interleaved timings are required before this catalog entry is considered delivered.

## Phase 3 post-JSON size review

The verified JSON tree measures **17,752 code lines**, leaving **2,248** beneath the 20,000 Phase 3 ceiling (`evidence/phase3/json-verified/loc.json`). Measured capability increments, including their tests and development tools, were **1,556** lines for search, **1,864** for find, and **2,148** for JSON; the complete checkpoint series is preserved in `evidence/phase3/size-review.json`. Fuzzy picking, structured diff, authenticated web search, production plugin-surface integration, and the versioned catalog/installer/doctor matrix still require independent conformance, hostile-path coverage, benchmarks, and clean-HOME installation tests. They cannot be completed in the remaining headroom without deleting safety evidence or weakening the counting method.

The ceilings are therefore transparently re-baselined to **30,000 Phase 3**, **38,000 Phase 4**, and **46,000 release code lines including tests and development tools**. These are ceilings, not targets; the counting method is unchanged, no coverage may be removed to fit them, and each later boundary requires another measured review. The reference all-tracked totals remain orders of magnitude larger (`evidence/phase0/reference-loc.json`), but no production-only or runtime-only ratio is claimed because the counting scopes differ.

## Phase 3 fuzzy-picking contract decision

- **Portable input and query:** `harness pick` reads one workspace-confined snapshot of nonempty, NUL-terminated, strict-UTF-8 candidates, capped at 1 MiB and 65,536 records. Queries are literal fuzzy subsequences or optional exact substrings with smart, sensitive, or insensitive case; fzf extended operators are deliberately outside v1. Empty queries match all candidates. Results contain input-order indices and text, never scores, so no ranking-weight parity is claimed. Limits are 1–512 and emitted JSON is capped at 1 MiB including LF.
- **Canonical boundary:** success is always exactly one canonical JSON value plus LF, with or without `--json`; the flag selects kind-only error envelopes. This avoids an ambiguous human format when candidates contain newlines and lets the dispatcher validate every successful delegate payload against snapshot indices, text, ordering, and truncation. Errors retain the stable 2/3/4/1 categories.
- **Backends:** native resolves smart case once, simple-folds query and candidates into one shared sensitive representation, and uses `pkg/fuzzy` match predicates; original candidate text is retained for output. A later empirical review rejected the initial raw-Unicode fzf comparison after reproducing accent extras and `İ`/titlecase misses. The fixed classic leaf now pins `0.75.0 (c7bf2b8e)` and encodes every prepared scalar as exactly six lowercase ASCII hex digits before using `--no-extended --no-sort --read0 --print0 --no-ignore-case`. Expected scalar subsequences/substrings are therefore guaranteed to occur as encoded byte subsequences/substrings. The leaf requires ordered inclusion of every native-expected encoded record, ignores possible mid-scalar extras, and emits only the portable result with original text; no raw-equality or special `İ` branch remains. Six bytes per scalar plus record NULs keeps the 1 MiB/65,536-record input below the independent 8 MiB prepared/raw bounds. Overrides are `HARNESS_PICK_NATIVE` and `HARNESS_PICK_FZF`; exact `HARNESS_PICK_DELEGATING=1` and `HARNESS_PICK_CORE=1` guard recursion. `--json` detection skips values of known value options, missing `self_path` fails closed instead of searching the CWD, and core capture is capped at the public 1 MiB boundary.
- **Snapshot and deadline ownership:** the dispatcher reads the confined snapshot once and sends those exact bytes to the leaf over bounded full-duplex stdin; the fixed leaf accepts them only with both `HARNESS_PICK_SNAPSHOT_STDIN=1` and `HARNESS_PICK_DELEGATING=1`. A modular wrapper changes the pathname after delegate start and proves that the result still comes from the dispatcher's generation. Arbitrary override delegates receive canonical/snapshot-shape validation only and remain trusted-administrator choices, not a sandbox. One clamped absolute `HARNESS_PICK_DEADLINE_NS` cannot be extended by the environment; folding, preparation, matching, writes, and waits check it. The leaf gets the public deadline, the dispatcher waits 50 ms longer, and the core waits 100 ms longer so inner process groups can be killed and reaped first; every hop rejects late success. `IoChild.abort` supplies the kill-and-reap boundary, and timeout tests require the delegate's `/proc` entry to be gone rather than zombie.
- **Native TUI:** `/pick` lists at most 512 sorted workspace entries and 64 KiB of names, filters in process with a cooperative 50 ms deadline, renders only the selection viewport through `text_untrusted`, inserts the selected name into the draft on Enter, and cancels on Esc. It never submits an agent turn itself and cannot open during a busy turn.
- **Core size:** the first scoring-based TUI link measured **2,188,448 bytes**, exceeding 2 MiB by **91,296 bytes**, and was rejected rather than re-baselined. Splitting fuzzy `is_subseq` from exact/scoring entry points removed the unneeded DP/ranking reachability and removed scoring from the headless fuzzy path too. After the self-contained diff forwarder was added, the combined core measures **2,094,880 bytes**, leaving **2,272 bytes** beneath the unchanged cap. Further core roots must re-measure this boundary.
- **Verification:** the increment adds independent Python match/canonical oracles, direct and delegated conformance, hostile-delegate/status/secret matrices, raw lifecycle and immutable-generation regressions, output-verified interleaved benchmarks, app frame/event tests, and a real PTY open/filter/select/cancel workflow. `evidence/phase3/diff-pick-final2/` records **177/177 debug and release Blood tests**, **256/256 pick conformance**, **81/81 pick modular**, **330/330** output-verified pick comparisons over 30 runs and eleven workloads, and **35/35** successful combined gate records. The measured tree is **21,761 code lines**, **23,743 total lines**, and **143 files**. Independent review of the hex redesign found no blocker and additionally completed 2,400 randomized matching trials with zero missing expected records. The independent Unicode oracle still does not cover every Unicode 18 scalar; this and other carried boundaries are listed in the evidence README. Hex encoding makes the optional fzf path slower on wide/long inputs; native remains the default and led every measured direct/delegated median.

## Phase 3 structured diff/edit contract decision

- **Canonical model:** `harness diff --workspace PATH --old PATH --new PATH [--backend native|git]` reads each confined regular file once, requiring strict UTF-8 without NUL, at most 1 MiB and 65,536 lines per side. LF splitting preserves CR and records final-newline flags; empty input and a single newline are distinct. Success is one canonical operation stream plus LF, capped at 1 MiB: equal runs use `{"op":"=","count":N}`, deletions and insertions carry their line text, and both EOF flags are explicit. Stable errors remain 2/3/4/1 and `--yes` is required. The existing atomic `write_file` exactly-one-`old_str` model-edit boundary is unchanged; diff is read-only inspection and patch application is not exposed.
- **Native algorithm:** deterministic suffix DP-LCS is used when the suffix table has at most 1,000,000 cells, with deletion preferred on ties. Larger inputs use a deadline-checked linear common-prefix/suffix pass with one central replacement; that fallback is valid and round-trip verified but is not claimed to be minimal. Forward and reverse application must reproduce the exact immutable input bytes before success.
- **Git adapter:** one optional `harness-diff` sidecar contains both backends, so there is no second leaf or snapshot-generation skew. The classic path pins `git version 2.56.1`, writes the already-read bytes to fixed `old`/`new` files inside a 0700 scratch directory with 0600 inputs, and removes the directory on every path. It runs `git diff --no-index --no-renames --unified=3` with a scrubbed environment and bounded raw capture. Strict unified parsing covers zero ranges and EOF markers and rejects binary/mode/rename/malformed output. Git's exit status and an independent reconstruction must exactly match the snapshots before the same native-canonical result is emitted. This is semantic verification, not a claim that git and native choose identical edit scripts.
- **Core and verification:** `app/diff_cli.blood` is a self-contained fixed-sibling forwarder with no diff/jsoncontract import or new app dependency. The sidecar enforces the requested 1–60000 ms deadline; the core has only a 65 s backstop, enforces the exact canonical diff grammar with a small cursor and per-string canonical re-encoding, and suppresses nonzero delegate streams. The combined evidence records **70/70 diff conformance cases (280 commands)**, **38/38 modular checks (48 commands)**, and **210/210 output-verified benchmark comparisons (840 commands)** over 30 runs and seven workloads. Native led every direct/delegated median. Follow-up independent review confirmed the canonical forwarder, UTF-8 prefix rejection, and mode-000 preflight and found no remaining blocker. The tree has **8,239 code lines** remaining under the 30,000 Phase 3 ceiling; web search, production plugin-surface integration, catalog/installer/doctor, and their test matrices still require measured increments rather than assumed headroom.
