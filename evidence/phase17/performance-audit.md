# Performance and leanness audit (Phase 17)

> Note: this document preserves the historical pre-parity Phase 17 scorecard
> snapshot below as provenance only. The restored
> `evidence/phase17/release-gate/` records were the historical Phase 17
> baseline gate (60/60), and the earlier failed fresh-gate attempt (stopped at
> a pre-existing `tests/harness_integration.py` TUI marker failure) is also
> historical and superseded.
>
> **Current final release gate:** the fresh post-verifier-fix gate passes
> **87/87 records** with Blood check/lint rc 0 (**5,673** visible advisories),
> debug **1107/1107** (1,038 executed, 69 cached), release **1098/1098**, LOC
> **163,066/175,000** over 455 files (production 109,118 / test 53,948; Blood
> 123,545, Python 37,520, Shell 1,039, C 962; headroom 11,934), clean-room
> **58 checks + 206 ACP checks**, release reproducibility **303**, bootstrap
> **74**, and parity **139 rows** (132 complete, 7 external). Current
> final binaries: `harness` 2,059,016 B sha256 `f857a22d…`,
> `harness-runtime` 4,950,312 B `62c73e47…`, `harness-acp` 2,600,328 B
> `fbad39b9…`, `harness-manager` 3,694,592 B `f1d91a81…` (glibc dynamic),
> `harness-native` 2,692,064 B `919e8ea3…` (glibc dynamic); release archive
> `harness-0.1.0-linux-x86_64-v3.tar.gz` 15,850,840 B sha256 `94c12ad2…`,
> lock_sha256 `d8906f46…`. Current canonical evidence is in
> `evidence/phase17/release-gate/`, `evidence/phase17/release-archive.md`,
> `evidence/phase17/release-acceptance.json`,
> `release-gate/release-bundle.json`, and
> `release-gate/bootstrap-integration.json`; extras/static-musl metrics are in
> `docs/parity.md` and `docs/parity.json`.
>
> **Current benchmark:** the final 15-rep interleaved reference comparison
> (`quick=False`, `reps=15`, `agent_reps=15`, seed 20261228, warm page cache,
> generated 2026-12-28T07:58:51Z) is recorded in
> `evidence/benchmarks/reference-vs-harness.json` and summarized in
> `docs/benchmarking.md` and `docs/decisions.md`. Honest remaining losses are
> binary size 2,059,016 vs 300,897 B and TUI idle RSS 5,008 vs 3,116 KiB; the
> TUI MCP presence check avoids walking the extension registry while remaining
> fail-closed. The scorecard and caps below are retained only as historical
> provenance of the pre-parity Phase 17 baseline, not as current gate results.

Historical Phase 17 snapshot (measured on Linux x86-64 `7.3.10-6-omarchy`, 20 CPUs), Blood `0.0.23
(#304e45c1, store vintage #ce5d0f30)`, with `bench/scorecard.py --reps 30
--sidecar-reps 10 --tool-runs 15 --idle-reps 30 --cold-reps 30`. Startup
children are pinned to CPU 0, every run's stdout/stderr hash is checked, and the
system page cache is explicitly **warm** (fresh-HOME is fresh configuration
state, not a cold page cache). Full raw data: `performance/scorecard/scorecard.json`
and `.md`; LOC: `performance/loc.json`; optional-component A/B:
`performance/optional-components.json`.

## Measured scorecard

| Area | Measurement |
|---|---|
| Startup `--version` | 0.519 ms median, 0.745 ms p95, 2,844 KiB max peak RSS (30 runs) |
| Startup `--help` | 0.264 ms median, 0.320 ms p95, 2,724 KiB max peak RSS (30 runs) |
| Populated `status --json` | 0.326 ms median, 0.346 ms p95, 3,408 KiB max peak RSS (30 runs) |
| Fresh-HOME `--version` | 0.249 ms median, 0.281 ms p95, 2,848 KiB max peak RSS (30 runs) |
| Reference startup (`--version` medians) | reference-a 286.100 ms, reference-b 0.209 ms, reference-c 4.990 ms (equivalent invocation only) |
| Interactive TUI idle RSS | 6,000 KiB median, 6,044 KiB p95 over 30 PTY runs (`/quit`, all clean) |
| TUI frame (microbench) | 16.08 µs median, 0 allocations / 0 heap bytes / 0 copies per steady-state frame |
| TUI input (microbench) | 8.75 µs median, 0 allocations / 0 heap bytes / 0 copies |
| TUI first frame | 35.29 µs median, 92 allocations, 291,872 heap bytes (startup path only) |
| Provider streaming (fake JSON v1) | 75.31 ms median, 82.55 ms p95 (7 runs) |
| Tool dispatch (`native-read`) | 22.46 µs median, 35.36 µs p95, checksum 400 (5×100 iterations) |
| Code Mode (`harness-codemode`) | 4.80 ms median, 8.13 ms p95 |
| MCP stdio handshake + tools/list | 21.08 ms median, 25.65 ms p95 |
| Extension discovery (installed v2 fixture) | 2.64 ms median, 4.18 ms p95 |
| Session resume | full 20.23 µs (9,120 B log), large 11.62 µs (2,106 B read of 4.31 MB), side 48.81 µs (65,557 B side payload), small 20.44 µs |
| Sidecar overhead | 7.28 µs median per call vs 0.59 µs in-process (12.39×, 10 reps; gate passed) |
| Package list / installer plan / apply | 4.17 ms / 33.72 ms / 28.22 ms medians |
| File-scoped cold startup (`POSIX_FADV_DONTNEED`) | `--version` 1.483 ms, `--help` 1.309 ms (not a system-wide cold claim) |
| System-wide cold cache | not measured (unprivileged; `/proc/sys/vm/drop_caches` denied) |

Search and JSON conversion are also output-verified in the scorecard:
native search is 1.115× the geometric mean of ripgrep paths; native JSON
direct is 1.000× (fastest) for every workload, 1.9–10.3× faster than direct
jq. These are absolute HarneSSS/reference measurements for equivalent local
fixtures, not model-inference claims.

## Binary sizes and caps

| Binary | Bytes | Ceiling | Headroom |
|---|---:|---:|---:|
| `harness` (launcher) | 1,617,976 | 2,097,152 (2 MiB) | 479,176 |
| `harness-acp` | 1,757,192 | 2,097,152 (2 MiB) | 339,960 |
| `harness-runtime` | 3,088,592 | 3,489,792 (3.328 MiB) | 401,200 |
| `harness-manager` | 2,929,448 | uncapped | — |
| `harness-native` | 2,369,328 | uncapped | — |
| `harness-bimg` | 827,296 | uncapped helper | — |
| Five required release binaries | 11,762,536 | — | — |

The runtime ceiling is the measured 3.328 MiB decision recorded in
`docs/decisions.md` (full provider/model catalog); launcher and ACP retain the
2 MiB ceiling. All enforced startup gates (`version`, `help`,
`status_populated`, `version_fresh_home`) pass: median ≤ 1.5 ms, p95 ≤ 2.0 ms,
max RSS ≤ 4,096 KiB.

## Optional components do not burden absent-feature startup/RSS

Interleaved A/B (identical isolated binary directories, 40 pairs for
`--version`/`--help`, 20 pairs for `status --json`, CPU pinned, every output
hash verified): removing `harness-rpc`, `harness-tool`, `harness-codemode`,
`harness-tool-echo`, and `harness-sdk-demo` produced byte-identical outputs and
statistically indistinguishable startup/RSS:

| Command | Present median/p95/RSS | Absent median/p95/RSS |
|---|---|---|
| `--version` | 0.282 / 0.519 ms / 2,606 KiB median (2,816 max) | 0.275 / 0.484 ms / 2,614 KiB median (2,816 max) |
| `--help` | 0.264 / 0.280 ms / 2,602 KiB median (2,644 max) | 0.265 / 0.309 ms / 2,582 KiB median (2,624 max) |
| `status --json` | 0.284 / 0.305 ms / 3,184 KiB median (3,200 max) | 0.291 / 0.331 ms / 3,056 KiB median (3,208 max) |
| TUI idle RSS | 5,892 KiB median, 5,948 p95 | 5,898 KiB median, 5,952 p95 |

All commands exited 0; TUI idle runs all exited cleanly via `/quit`. The A/B
shows optional binaries are not loaded by startup paths and their presence
adds no measurable startup or RSS cost.

## LOC and component distribution

`bench/loc.py` (tokei 15 for C/Python/Shell, with a Python fallback when tokei
is unavailable; its Blood counter because tokei 15 lacks a Blood grammar)
reports **378 files / 120,867 lines / 108,980 code lines**: 69,671 production
code lines (235 files) and 39,309 test code lines (143 files). Largest
production components by code lines: `app` 37,425, `core` 20,865, `manager`
14,644, `bench` 4,132 (tooling), `plugin` 2,519, `codemode` 2,281, `bllama`
977, `extension` 915, `jsoncontract` 819, `sdk` 484. Per-file and
per-component detail is in `performance/loc.json`.

## Decisions and residual limits

- Runtime cap raised only to 3.328 MiB with the provider/model catalog; the
  image codec remains isolated in `harness-bimg` so launcher/ACP stay under
  2 MiB. Measured sizes above leave 339,960 B and 401,200 B headroom.
- `blood lint --fix` removed 954 warnings (mostly redundant literal clones).
  The remaining 193 warnings are covered by a documented `blood-lint.json`
  allowlist (conditional test assertions, deliberate `silent_catch`/
  `empty_catch_swallow` cleanup paths, ownership-driven `clone_in_loop`,
  public exports exercised through SDK/tests, and intentional unused locals);
  2,738 advisory findings remain visible and do not fail the gate. This is
  recorded in `docs/decisions.md` rather than deleting coverage or hiding
  findings silently.
- Cold page-cache measurement requires root and is explicitly not claimed;
  warm and file-scoped cold numbers are labelled separately.
- Reference binaries are host-local (`/tmp/harnes-refs`), pinned by SHA-256 in
  `scorecard.json`, and only equivalent non-network operations are compared.
