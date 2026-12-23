# Phase 0 decision record

## Scope and compatibility

- **Command:** `harness`; **project:** HarneSSS; **initial version:** 0.1.0; **license:** MIT.
- **Initial verified target:** Linux x86-64-v3 only, on the recorded host. No macOS or Windows support is claimed until those targets are built and tested.
- **Providers:** an OpenAI-compatible streaming provider first and Anthropic second, both using API keys. Recorded fixtures and a deterministic fake provider are the CI boundary; live credentials are not required.
- **HTTPS:** system `/usr/bin/curl` with the host libcurl/OpenSSL stack. Blood TLS and cryptography are not used for production transport. The external stack still receives the Phase 5 security review before release.
- **Compatibility:** pre-1.0 APIs may change with explicit release notes. Persisted frames and extension messages carry format version 1; readers reject unsupported versions rather than guessing.
- **Security boundary:** Phase 0 packages declare explicit capabilities; the echo plugin depends only on framing and stdio. The production permission layer, project trust, secret redaction, and path/network/process approval defaults are Phase 2 gates, not claims about the current spike.

## Architecture decisions

| Area | Decision | Evidence |
|---|---|---|
| Package layout | Separate `frame`, `core`, `app`, test-only `pty`, and declared sidecar packages at real capability/deployment boundaries; do not merge them into a monolith | `workspace.blood`, `*/package.blood` |
| Agent surfaces | One event-driven core with TUI, headless CLI, and later ACP adapters | Phase 1 entry criterion |
| Extension transport | **Accept** lazy persistent sidecars for optional/isolatable tools; **reject** them for hot in-process paths. Blood 0.0.19 exposes no runtime `dlopen`/`dlsym` equivalent | `core/extension/`, `plugin/echo/`, `extension/`, `evidence/phase0/sidecar.json` |
| Wire format | Magic `HNS1`, version, reserved header bytes, u64 little-endian length, CRC32C, then payload; CBOR where structured data is needed; 64 MiB maximum; encode and decode both reject oversize | `frame/frame.blood`, `frame/` tests |
| Session format | Sequenced checked frames in an append-only log; recovery truncates an invalid tail but refuses corruption followed by later valid frames; atomic snapshots plus tail-only resume | `core/session/session.blood`, `core/session/session_tests.blood` |
| Checksums | CRC32C for accident detection only, never authenticity or security | `frame/frame.blood`; artifact signatures remain a Phase 3/5 requirement |
| TUI | Blood `pkg/tui`/`pkg/terminal`, retained frames and differential output. The spike proves bounded viewport rendering and sanitization; transcript virtualization is **not yet implemented** and remains a Phase 1 requirement | `app/ui/`, `app/bench/micro.blood` |
| PTY | Test-only external `pkg/pty`; production shell tools use controlled pipes unless a PTY is explicitly requested. FFI allowlist: `blood_pty_*`, `read`, `write`, `close`, `poll`, `fcntl`, `usleep`, `kill` | `pty/package.blood`, `pty/pty_tests.blood` |
| Source size | No `util`/`common`/`misc` modules, no generated-source layer, no abstraction without a second implementation or fake; spike-only code must be pruned or replaced as production code arrives | `bench/loc.py`, phase LOC gates below |

## Initial author-curated catalog decision

This is the Phase 3 catalog contract, not a claim that these integrations already exist. Every backend must pass the same correctness, cancellation, permission, and performance fixtures.

| Capability | Blood choice | Modern external choice | Provisional default |
|---|---|---|---|
| Content search | `pkg/walk` + `pkg/regex` | `ripgrep` (`rg`) | Fastest correct backend; `rg` until native parity is proven |
| File discovery | `pkg/walk` | `fd` | Fastest correct backend on identical ignore-file fixtures |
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
| 24-row, 80x24 TUI frame p95 | ≤ 16 ms | 16.325 µs | Pass; this replaces the invalid old “100-row in 80x24” label |
| 24-row TUI allocations / copies | 0 / 0 per timed iteration | 0 / 0 | Pass |
| Frame round-trip | Record baseline and prevent regression | 81.466 ns median, 82.135 ns p95; 2 allocations, 96 heap bytes, 0 copies per timed iteration | Baseline recorded |
| Sidecar transport spike | p95 ≤ 5 ms, excluding tool work | 11.194 µs p95; 9.755 µs median; 30/30 checksums | Spike passes; production dispatch gate remains forward |
| In-process framing comparison | Record baseline | 0.134 µs p95; 0.117 µs median | Sidecar/in-process median ratio: 83.43x; keep hot paths in process |
| Native tool dispatch overhead | p95 ≤ 100 µs, excluding tool work | Not implemented | Forward gate |
| Snapshot plus tail resume | p95 ≤ 50 ms; no full-history replay | Correctness/tail-read spike only; no performance run | Forward gate |
| Search backends | Within 10% of fastest correct backend on identical fixtures | Not implemented | Forward gate |
| Total source code including tests/tools | Phase 1 ≤ 3500; Phase 2 ≤ 5000; Phase 3 ≤ 8000; Phase 4 ≤ 11000; release ≤ 13000 lines | **2761 code lines**, 3130 total lines, 36 files | Phase 0 recorded; later gates forward |

The provisional Phase 1 ceiling was 2500 lines before the required hostile-path tests and real transport spikes existed. Phase 0 measured 2683 lines after removing a redundant fixture and 2761 after adding the final hostile-path tests and total-deadline handling, so that obsolete ceiling would reward deleting safety evidence. The Phase 1 ceiling is transparently re-baselined to **3500**, with only 739 lines of headroom; Phase 1 must prune or replace spike-only scaffolding. The Phase 2–release ceilings and the final 13,000-line release limit are unchanged. These are ceilings, not targets. The current reference source-size comparison is recorded below and must be recomputed for the final release.

## Reference position

The primary target is **R1 0.0.21**. R2 0.7.0 (`ef8a70531bbd`) is the secondary native target. R3 1.10.0, R4 0.179.0, R6 1.64.0, and R5 2.6.7 were also measured.

In the authoritative 30-run post-restructure comparison, no acquired reference was faster than R1 on equivalent `--version` or `--help`. HarneSSS passed its absolute startup/RSS/binary gates and was faster than R2, R3, R4, R6, and R5 on those two commands, but **remained slower than R1 on both**. No overall fastest claim is made. Reference status workloads are not equivalent and are not timed comparatively.

### Source-size position

HarneSSS currently has **2761 code lines including tests and development tools**. The reference counts below use tokei 15 at the recorded shallow-clone commits; “production” removes only documented test/bench/vendor/generated files. HarneSSS is smaller than every total and every conservative production subtotal, but this is not a perfectly normalized runtime-only comparison: reference inline tests cannot all be separated, unrecognized tracked files contribute zero, and HarneSSS uses its documented Blood counter because tokei has no Blood definition.

| Repository | Commit | All tracked source code lines | Production subtotal code lines |
|---|---|---:|---:|
| R3 | `1d0af9bd082f` | 1,757,566 | 723,265 |
| R1 | `1613b10da563` | 2,069,035 | 1,361,162 |
| R2 | `dd5a0d961cb2` | 7,009,747 | 917,815 |

The complete methodology, exclusions, per-language counts, and limitations are in `evidence/phase0/reference-loc.json`; independent exclusion-set and totals reconciliation passed for all three repositories in `evidence/phase0/logs/reference-loc-validation.log`. In particular, R1 retains a rough ~639k lines of inline Zig tests in its production subtotal, so no precise runtime-only ratio is claimed.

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
