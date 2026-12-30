# Benchmarking and performance gates

All benchmark tooling is development-only. Measurements must verify output/checksums, disclose page-cache state and variance, and avoid unsubstantiated "fastest" claims.

## Startup and reference scorecard

```sh
# Interleaved startup comparison against local reference binaries
# (auto-fetches pinned musl sysroot if BLOOD_MUSL_SYSROOT is unset; builds static musl full-z)
bench/run_startup.sh evidence/startup 30

# Reproducible single-command scorecard (startup + RSS + binaries + features)
python3 bench/scorecard.py --out evidence/phase7/scorecard --reps 30 --sidecar-reps 10 --tool-runs 15 --idle-reps 30 --cold-reps 30
```

- `bench/compare.py`/`run_startup.sh` and `bench/scorecard.py` use the C runner (`posix_spawn` + `wait4`, `CLOCK_MONOTONIC`) to isolate wall time and `ru_maxrss`. Every measured run must match preflight exit code and stdout/stderr SHA-256/bytes. `run_startup.sh` ensures the pinned musl sysroot through `scripts/fetch_musl_sysroot.sh` when `BLOOD_MUSL_SYSROOT` is unset and builds the benchmark harness with `--target x86_64-unknown-linux-musl --lto full --opt z`.
- Measured startup children are pinned to one available CPU via `sched_setaffinity` (`HARNES_CPU_PIN` overrides the automatic lowest-available choice) to remove migration/frequency-scale variance; `run-metadata.json` and the scorecard record `cpu_pin`. Cold-cache measurements use the same C runner and pin.
- Only equivalent, non-network commands are compared across tools: `--version`, `--help`, and fresh-HOME `--version`. HarneSSS `status --json` is absolute over populated private config/lock state; reference status commands are not equivalent and are not timed.
- **Page cache and RSS:** warm startup numbers are compared directly; fresh-HOME measures fresh configuration with a warm page cache, not cold startup. `bench/idle_rss.py` and the scorecard measure interactive idle RSS of `harness tui --fake` in an isolated PTY (first frame + settle, launcher/runtime VmRSS tree, clean `/quit` exit). `bench/cold_cache.py` and the scorecard record a clearly labeled **file-scoped cold** variant (`POSIX_FADV_DONTNEED` on the release binaries before each run) and attempt a true system-wide cold run when root can write `/proc/sys/vm/drop_caches`; when unprivileged they record the exact skip reason and never label fresh HOME or file-scoped eviction as system-wide cold. Startup peak `ru_maxrss` via wait4 is reported separately from interactive idle RSS.
- `scorecard.py` also records binary sizes, four `blood bench` microbenchmarks (median/p95, iters/sample, allocs/iter, heap bytes/iter, buffer copies/iter), search CLI vs ripgrep (`bench/search.py`), JSON conversion vs jq (`bench/json_bench.py`), dispatch, session resume, and sidecar overhead. Feature measurements verify their own output/checksums and are labeled absolute where no cross-harness equivalent exists.
- Reference paths, versions, and SHA-256 hashes are pinned in `scorecard.json`. Local reference binaries are not committed; one launcher-wrapper reference (not full package size) is recorded as a note. Reference commands are supplied by a host-local manifest (`$HARNES_REFS_JSON`, defaulting to `$HARNES_REF_ROOT/refs.json`).
- **Claim policy:** report measured medians and variance; a "fastest" claim requires the workload actually won and independently reproduced. Phase 7 reproducible artifacts are under `evidence/phase7/scorecard/`; Phase 6, P5.8, and P5.7 evidence remains historical.

## Comparative agent benchmark (opaque labels)

```sh
python3 bench/compare_agents.py --reps 11 --out evidence/benchmarks/agents-final.json
python3 tests/agent_benchmark_smoke.py   # self-contained synthetic smoke test
```

`bench/compare_agents.py` compares equivalent, non-network operations between
HarneSSS and locally installed reference agents named by **opaque labels**
(`reference-a`, `reference-b`, `reference-c`). Reference labels, paths,
versions, and digests are supplied only by a host-local external manifest, read
from `HARNES_AGENT_REFS_JSON`, `$HARNES_REF_ROOT/agents.json`, or
`bench/agents.json` (in that order). Manifest schema:
`{"refs":[{"name":"reference-a","path":"/abs/path","version":"x.y.z","tui_args":[],"env":{}}]}`;
paths and reference names are never committed, and reports omit absolute paths
(recording only labels, versions, and SHA-256 digests). `--tools` selects a
comma-separated subset of `harness` plus manifest labels; `--skip-tui` skips
PTY TUI metrics; `--reps` defaults to 11; `--idle-seconds` defaults to 2.0.

Metrics (all output-verified where applicable):

| Metric | Unit | Measurement |
| --- | --- | --- |
| `version_warm_ms` | ms | `--version` spawn on a warm, pre-initialised isolated profile via `bench/runner.c` |
| `version_fresh_home_ms` | ms | `--version` spawn with a brand-new isolated HOME/XDG per rep (warm page cache; fresh configuration state, not cold cache) |
| `help_warm_ms` | ms | `--help` spawn on a warm isolated profile via `bench/runner.c` |
| `tui_first_frame_ms` | ms | PTY fork to first output chunk containing visible printable content (ANSI stripped; terminal queries answered and skipped; setup/login screens count) |
| `tui_input_redraw_ms` | ms | After 0.3 s output quiet, one `a` keypress to first subsequent visible output chunk |
| `tui_idle_rss_kib` | KiB | Process-tree VmRSS after first frame settles and idles for `--idle-seconds` |
| `binary_size_bytes` | bytes | Implementation executable bytes (launcher scripts resolved to the implementation and recorded separately) |

CLI children run via `bench/runner.c` (`posix_spawn` + `wait4`,
`CLOCK_MONOTONIC`) with allowlisted environments, isolated HOME/XDG dirs,
dead-port proxy tripwires, and no credentials; every rep is checked for exit
code, nonempty stdout, empty stderr, and byte-identical preflight output. TUI
children run in a 100x30 `xterm-256color` PTY with a minimal terminal-query
responder; children are pinned to one CPU and order is shuffled per repetition
using a deterministic per-metric seed serialized in the report (`orders` holds
the label sequence and `orders_meta` records the label, `zlib.crc32` seed,
seed algorithm, and shuffle rule). TUI repetitions with errors or incomplete
samples are excluded and listed per row under `excluded`; such rows are never
marked `ok`. The page cache is never dropped and no model inference or network
request is performed.

`tests/agent_benchmark_smoke.py` builds its own temporary external manifest and
fake executable scripts, then validates the report schema, statistics,
interleaving, launcher detection, path-free output, and `--tools`/`--skip-tui`
options without host reference binaries.

**Historical 11-rep result on this workstation (superseded by the final 15-rep
reference comparison above; binary 2,007,024 B is historical)** (`evidence/benchmarks/agents-final.json`,
created 2026-12-27T21:43:06Z, x86-64-v3, warm page cache, pinned CPU): metric
winners are HarneSSS 5, `reference-a` 1 (`version_warm_ms` 0.187 ms vs HarneSSS
0.189 ms, within the 5% fastest set), `reference-b` 1 (binary size), and
`reference-c` 0; fastest-set counts (within 5%) are HarneSSS 6, `reference-a`
1, `reference-b` 1, `reference-c` 0. HarneSSS medians: `version_warm_ms` 0.189
ms (p95 0.234), `version_fresh_home_ms` 0.184 ms (p95 0.228), `help_warm_ms`
0.174 ms (p95 0.200), `tui_first_frame_ms` 4.367 ms (p95 4.565),
`tui_input_redraw_ms` 0.671 ms (p95 0.999), and `tui_idle_rss_kib` 4,716 KiB
(p95 4,716). On `binary_size_bytes`, HarneSSS is 2,007,024 B versus
`reference-a` 18,405,032 B, `reference-b` 300,897 B, and `reference-c`
123,738,288 B; `reference-b` wins binary size only. All agents' absolute timings
are lower in this host-frequency run; relative wins are unchanged. These are
medians for this host and workload only, not a universal claim.

## Coding agent benchmark (offline mock / optional live)

```sh
python3 bench/compare_coding_agents.py --mode mock --out evidence/benchmarks/coding-agents.json
python3 tests/coding_benchmark_smoke.py
```

`bench/coding_tasks/` defines six deterministic offline tasks (`fix-average`,
`add-clamp`, `fix-settings`, `csv-total`, `stats-median`, `fix-imports`) with
fixtures under `fixtures/` and hidden per-task verifiers under `verifiers/`.
Each agent runs in a fresh isolated HOME/XDG/workspace profile and passes a
task only when it exits 0 and the verifier succeeds. `bench/mock_coding_provider.py`
is a loopback OpenAI-compatible SSE provider that emits scripted tool calls
(`bwrite` actions) selected from the task marker in the prompt. Mock mode
therefore measures the harness/protocol and tool loop, not model coding
quality. `bench/compare_coding_agents.py` also accepts a host-local neutral
external manifest (`HARNESS_CODING_AGENTS_JSON`, `$HARNESS_REF_ROOT/coding-agents.json`,
or `bench/coding-agents.json`) with opaque labels (`reference-a`, ...),
per-agent args/env, and optional prompt-on-stdin; reports contain labels, task
outcomes, binary digests, and provider counters, with no host paths or tokens.
Live mode (`--mode live --provider ... --model ...`; bearer token read from
`harness auth print-bearer-token` in memory and passed only as
`HARNESS_RUNTIME_API_KEY`) runs the same tasks and model against configured
agents.

**Claim policy:** a mock-mode score is a protocol/tool-loop task-completion
score for the scripted provider; it is not a claim about model coding ability
or real-world agent quality. A live-mode score compares only the recorded
agents on the same six tasks and recorded model, host, and configuration, and
is not a universal ranking. Report task pass counts and scores together with
the mode, model, task set, and binary digests; never present mock scores as
live model-quality results or extrapolate beyond the recorded run. The
committed mock-mode report is `evidence/benchmarks/coding-agents.json`;
external labels appear only when a host-local manifest is supplied.

## Static-musl build hillclimb

`scripts/fetch_musl_sysroot.sh` downloads and verifies the pinned musl `1.2.6`
source (`d585fd3b613c66151fc3249e8ed44f77020cb5e6c1e635a616d3f9f82460512a`) and
builds a `--disable-shared` sysroot (cached under
`${XDG_CACHE_HOME:-$HOME/.cache}/harness-musl-sysroot` or
`HARNESS_MUSL_SYSROOT`). Release/helper binaries are built with
`BLOOD_MUSL_SYSROOT=<root> blood build --target x86_64-unknown-linux-musl --lto full --opt z`,
removing dynamic-loader startup work while staying under the launcher/runtime/ACP
size caps. Final binaries: `harness` 2,817,128 B (sha256 `224c7861…`),
`harness-runtime` 6,621,608 B (`b7525ac8…`), `harness-acp` 3,543,976 B
(`7899bad9…`), all static musl full-z; `harness-manager` and `harness-native`
intentionally remain glibc dynamic (`4,564,712 B` sha256 `3d1a6b14…` and
`3,453,080 B` sha256 `d7fbfc29…`, `blood build --lto full --opt z`): the
test-only `tests/extension_integration.py` `LD_PRELOAD` swap interposer
requires the dynamic loader, and the static-musl native search build regressed
search throughput ~2.2x beyond the search A/B 1.05 budget. The benchmark
harness binary is static musl.

## Comparative reference harness benchmark

`bench/compare_reference.py` compares `./harness` with a separately built
reference harness (`--reference PATH`, neutral label `reference` in outputs)
using `bench/mock_provider.py` on loopback HTTP/SSE with proxy tripwires and
isolated HOME/XDG/workspace profiles. It measures binary size, warm and
fresh-HOME `--version`/`--help`, startup peak RSS, TUI first frame and idle
RSS, one headless ask turn, an 8-item cooperative `each` fleet, and a
sandboxed shell probe (`on` vs `off`, with medians and on/off delta/ratio).

```sh
python3 bench/compare_reference.py --harness ./harness \
  --reference /path/to/reference-harness --reps 15 --agent-reps 15 \
  --json-out evidence/benchmarks/reference-vs-harness.json
```

Earlier quick runs used `--quick` (5 reps) for smoke checks. Final recorded
run (`quick=False`, `reps=15`, `agent_reps=15`, seed 20261228, warm page cache
never dropped, Linux x86-64 `7.3.11-1-omarchy`, CPU pinned to 0, generated
2026-12-28T07:58:51Z; evidence
`evidence/benchmarks/reference-vs-harness.json`): harness `harness 0.1.0`
2,059,016 B sha256
`f857a22d43c04a137f0b0b98e08dfcee1b16bbe8acb566d4b0802ce8bbb0abc7`,
reference `reference 0.2.2` 300,897 B sha256
`e4ac04ef1252b6c46f8e15a1971e913b69a3dd9a24540334cc998d6219644008`.
Final gate release binaries under Blood 0.0.28 include `harness-runtime` 6,621,608 B
sha256 `586bf68cec3bb3c3176cff9ecdc9a6eca1b6abb50d1049e752ed46ee55bf922a`.
The 15-rep reference comparison above was recorded before the 0.0.28 re-cut;
the quality fixes changed binary sizes/hashes but were verified by the full gate.

| Metric | HarneSSS | reference | reference/HarneSSS |
|---|---:|---:|---:|
| binary size (B) | 2,059,016 | 300,897 | 0.146136 |
| version warm (ms) | 0.1386 | 4.8475 | 34.974747× |
| startup peak RSS (KiB) | 1,692 | 2,568 | 1.517730× |
| help warm (ms) | 0.1301 | 4.8038 | 36.923905× |
| version fresh HOME (ms) | 0.1319 | 4.9481 | 37.514026× |
| TUI first frame (ms) | 7.4116 | 12.1593 | 1.640577× |
| TUI idle RSS (KiB) | 5,008 | 3,116 | 0.622204× |
| ask turn (ms) | 4.1288 | 11.1653 | 2.704248× |
| 8-item `each` fleet (ms) | 11.4017 | 47.1512 | 4.135453× |
| sandbox shell probe (ms) | 10.1426 | 19.6172 | 1.934139× |

Remaining losses are stated explicitly: the reference is smaller on binary
size (2,059,016 B vs 300,897 B; ratio 0.146136) and lower on TUI idle RSS
(5,008 KiB vs 3,116 KiB; ratio 0.622204), an honest structural loss in the
static HarneSSS build rather than a startup-path regression; the TUI MCP
presence check avoids walking the extension registry while remaining
fail-closed. Startup peak RSS is lower for HarneSSS (1,692 KiB vs 2,568 KiB).
The sandbox on-minus-off median delta was 0.2432 ms (on/off ratio 1.024567;
off median 9.8994 ms) for HarneSSS versus 5.0453 ms (1.346235; off median
14.5719 ms) for the reference; on-off deltas are benchmark-noisy, so compare
them with caution. `each` peak RSS was 4,608 KiB versus 9,724 KiB. Both
tools' agent metrics use `--fake`/loopback fixtures with verified final
text/rows, and errored or incomplete samples are excluded. These are local
warm-cache measurements, not absolute performance claims.

## Feature benchmarks and regression gates

```sh
python3 bench/dispatch.py evidence/dispatch ./harness
python3 bench/session_resume.py evidence/resume ./harness
bench/run_sidecar.sh evidence/sidecar.json 30
python3 bench/search.py evidence/search.json --harness ./harness --native ./harness-native --runs 90
python3 bench/find.py evidence/find.json --harness ./harness --native ./harness-find --fd ./harness-find-fd --runs 30
python3 bench/json_bench.py evidence/json.json --harness ./harness --native ./harness-json --jq ./harness-json-jq --runs 30
python3 bench/pick.py evidence/pick.json --harness ./harness --native ./harness-pick --fzf ./harness-pick-fzf --runs 30
python3 bench/diff.py evidence/diff.json --harness ./harness --diff ./harness-diff --runs 30
python3 bench/search_ab.py evidence/search-ab.json --baseline-dir /path/to/older/binaries --current-dir . --runs 150 --budget 1.05
```

- **Regression budget:** search A/B uses interleaved same-session baseline/current runs, all 12 version/path entries rotated through every position, baseline/current pair order swapped every 12-round block, output verification, and rejects when the 95% bootstrap lower bound of the paired median ratio exceeds 1.05. The baseline must be built from an earlier commit (a baseline copied from current binaries reports `identical-binaries` without timing).
- **Startup gates:** `bench/run_startup.sh` enforces HarneSSS median ≤ 1.5 ms, p95 ≤ 2.0 ms, max RSS ≤ 4,096 KiB for version/help/status/fresh-HOME, with 30/30 verified runs. These are absolute gates, not comparisons against reference speed.
- **Binary size/LOC gates:** gate records enforce `harness` ≤ 2,883,584 bytes, `harness-acp` ≤ 3,670,016 bytes, and `harness-runtime` ≤ 6,815,744 bytes (measured re-baselines; see decisions); `harness-manager` and `harness-native` are recorded but uncapped. Use `HARNESS_LOC_LIMIT=200000` for the current `bench/loc.py --max-code` ceiling; Blood is counted by `loc.py`, C/Python/Shell by `tokei` or the documented fallback. Current measured sizes/hashes under Blood 0.0.28: `harness` 2,817,128 B `224c7861…` (cap 2,883,584; 121,560 headroom), `harness-runtime` 6,621,608 B `b7525ac8…` (cap 5,767,168; 275,480 headroom), `harness-acp` 3,543,976 B `7899bad9…` (cap 3,670,016; 189,016 headroom) — all static musl full-z — `harness-manager` 4,564,712 B `3d1a6b14…` (glibc dynamic full-z, uncapped), and `harness-native` 3,453,080 B `d7fbfc29…` (glibc dynamic, uncapped); current LOC 193,845 code lines across 484 files (Blood 146,964, Python 44,744, Shell 1,175, C 962; ceiling 200,000, headroom 4,533). Check headroom before adding code.
- Dispatch/session/sidecar tests verify fixed invariants (checksum 400/payload 4, byte-read shapes, sidecar payload checksums and persistent PIDs) and p95 ceilings (100 µs dispatch, 50 ms resume, 5 ms sidecar). `blood bench` checksum fields include time-based calibration batches and can vary across reruns; use saved runs carefully (see P5.7 M-1).
- `web_search_benchmark.py` compares fake vs loopback curl outputs; it requires no live web credentials.

## Blood profiling and microbenchmarks

```sh
blood bench -k bench_ --samples 5 --min-ms 300
blood --json bench -k bench_ --samples 5 --min-ms 300 --save evidence/bench.json
blood bench -k bench_ --compare evidence/previous-bench.json
blood profile --bin ./harness --alloc --runs 3 -- search --workspace /tmp/ws --pattern x --backend native --yes --json
blood profile --bin ./harness --alloc --heap-live --runs 3 -- dispatch-bench
blood profile harness.app.main --release --asm --fn encode_search_result
```

- `blood profile --bin` measures allocations, heap-live bytes, and function-level sites on existing binaries; `--asm` requires an entry and `--fn`. `--lines` is unavailable on this host (no `perf`; SIGPROF line sampling unsupported); record that limitation when profiling.
- PGO was trialed and **rejected** for release (1134 live functions unprofiled across 60/74 units; inconclusive duels; profile archived under `evidence/phase5/p5-7-profiling/pgo/`). SIMD and root-fd caching were not taken (allocation/copy bottleneck; mount-namespace risk).
- Microbenchmarks (`app/bench/micro.blood`): frame roundtrip, TUI first frame, TUI frame, TUI input. Report allocs/iter, heap bytes/iter, and copies/iter alongside timing; do not use `peak_rss_bytes` from `blood bench` for process comparisons (it can inherit the compiler high-water mark).
- Benchmark commands and evidence rules are also summarized in `bench/README.md`.
- The Phase 7 gate also runs `bench/idle_rss.py` (`idle-rss` record) and `bench/cold_cache.py` (`cold-cache` record), and the full release scorecard records both alongside the startup comparison, binary sizes, feature benchmarks, and variance.

<!-- release-metrics:start -->
**Release metrics** (generated by `scripts/regen_release_metrics.py`; do not edit):

- Release: `0.1.0` (`stable`, `linux-x86_64-v3`); archive `harness-0.1.0-linux-x86_64-v3.tar.gz` — 19,753,458 bytes, SHA-256 `35b039c330774d0d57dd0683df8c0151021c76e68e0ea24a4c319ebc8c5ad958`; `release.lock` SHA-256 `61d65be1a670f771c91100f399a84ef09f349d3f457c2cac134f9b8b3ecc09c6`
- Caps: `harness` ≤ 2,883,584 B, `harness-acp` ≤ 3,670,016 B, `harness-runtime` ≤ 6,815,744 B, LOC ≤ 200,000 code lines
- Binaries: `harness` 2,817,128 B (`224c78610549bfb79b8e9c687971576c21240cb7a868cde4698bcdf88240f3fb`), `harness-runtime` 6,621,608 B (`b7525ac8f1c7385f070eb2cc8b2adbd09d90c6505254cf5a0d53243097d1fc7d`), `harness-acp` 3,543,976 B (`7899bad9c9f3e87ef4cae5b83d038ed02e359b9f860bee8b9b4e8bcc75a88af1`), `harness-manager` 4,564,712 B (`3d1a6b1489f0f220d0901333fe7b2076b9931df5e399926816bf7b947c376058`), `harness-native` 3,453,080 B (`d7fbfc29143a3de8540b5e16334c75caa9d219762c0c6a1ef3cb53b87a6be2ee`)
- LOC: 193,845 code lines across 484 files (production 133,371, tests 60,474; Blood 146,964, Python 44,744, Shell 1,175, C 962); LOC ceiling 200,000 code lines
- Gate: 96/96 records passed; debug tests 1,242/1,242 (875 executed, 367 cached); release tests 1,233/1,233; lint rc 0, 8,447 visible advisories
- Checks: reproducibility 310; bootstrap integration 74; parity 139 rows (132 complete, 7 external); closure audit 20 checks/0 failures; platform matrix 32
<!-- release-metrics:end -->
