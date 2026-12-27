# Comparative agent benchmarks (opaque host-local labels)

`bench/compare_agents.py` measures equivalent, non-network operations across
HarneSSS (`./harness`) and locally installed reference agents named by opaque
labels in an external, host-local manifest. It is interleaved (labels shuffled
per repetition with a deterministic per-metric seed that is stored in the
report), CPU-pinned, and uses isolated
temporary HOME/XDG profiles with a dead-port proxy tripwire and no real
credentials or API keys. Reports store labels, versions, SHA-256 digests, and
binary/launcher sizes only: **no paths** and no product names.

## External manifest

Reference binaries and isolation environment live outside the repository.
Create a host-local JSON manifest:

```json
{
  "refs": [
    {
      "name": "reference-a",
      "path": "<host-local-executable>",
      "version": "0.0.21",
      "tui_args": [],
      "env": {}
    },
    {
      "name": "reference-b",
      "path": "<host-local-executable>",
      "version": "0.2.2",
      "tui_args": [],
      "env": {"EXAMPLE_ISOLATION_DIR": "{root}/agent-config"}
    }
  ]
}
```

- `name`: opaque label, nonempty, unique, and not `harness`.
- `path`: executable on the host.
- `version`: expected version substring checked against `--version` output
  and stored in reports instead of raw third-party version text.
- `tui_args`: extra argv passed when starting the reference TUI (default `[]`).
- `env`: optional per-reference isolation variables; `{root}` expands to the
  temporary profile root. Reference entries should set their own config/cache
  paths and any offline/no-update flags here rather than in repository source.

Manifest lookup order: `HARNES_AGENT_REFS_JSON`, then
`$HARNES_REF_ROOT/agents.json`, then `bench/agents.json`. For the recorded
runs the manifest was supplied through `HARNES_AGENT_REFS_JSON` and mapped
`reference-a` -> v0.0.21, `reference-b` -> v0.2.2, and `reference-c` ->
v1.11.0 (all with `tui_args: []`). The manifest itself stays outside the repo.

## Usage

```sh
HARNES_AGENT_REFS_JSON=/host/local/agents.json \
  python3 bench/compare_agents.py --reps 11 --out evidence/benchmarks/agents-final.json

python3 bench/compare_agents.py --tools harness,reference-a --reps 5 --skip-tui
python3 tests/agent_benchmark_smoke.py   # self-contained synthetic smoke test
```

Options: `--reps`, `--tools` (comma-separated `harness` and manifest labels),
`--out`, `--harness`, `--skip-tui`, `--idle-seconds`. `--harness` defaults to
`./harness`.

## Metrics

| Metric | Unit | Measurement |
| --- | --- | --- |
| `version_warm_ms` | ms | `--version` spawn on a warm, pre-initialised isolated profile via `bench/runner.c` |
| `version_fresh_home_ms` | ms | `--version` spawn with a brand-new profile per rep via `bench/runner.c` |
| `help_warm_ms` | ms | `--help` spawn on a warm isolated profile via `bench/runner.c` |
| `tui_first_frame_ms` | ms | PTY fork -> first output chunk with printable content (ANSI stripped; setup/login screens count) |
| `tui_input_redraw_ms` | ms | After 0.3 s output quiet, one `a` keypress -> first visible output chunk |
| `tui_idle_rss_kib` | KiB | Process-tree VmRSS at `--idle-seconds` (default 2.0 s) after first frame |
| `binary_size_bytes` | bytes | Implementation executable bytes (shell launcher detected generically and recorded separately by size/SHA-256) |

CLI children are timed by `bench/runner.c` (`posix_spawn` + `wait4`,
`CLOCK_MONOTONIC`) and validated on every rep: exit code 0, nonempty stdout,
empty stderr, byte-identical to preflight. `--version` outputs must also be
distinct across labels and match the manifest version when supplied. TUI
children run in a 100x30 `xterm-256color` PTY; a minimal responder answers
DSR/DA and OSC color queries so setup screens can finish, and query-only
chunks are not counted as visible output. Reports include raw samples,
ordered label sequences (`orders`), the per-metric order metadata
(`orders_meta`: label, `zlib.crc32` seed, seed algorithm, and shuffle rule),
medians, nearest-rank p95, fastest set (within 5% of the fastest median), and
winner per metric. TUI repetitions are usable only when the child settles,
answers the input probe, and stays alive through the idle RSS sample with no
sample error; excluded repetitions stay in `tui_samples` and are listed per
metric in each row's `excluded` entries, and a row is never marked `ok` when
any sample was excluded. The page cache is never dropped; fresh-HOME measures
fresh configuration state, not cold cache. No model inference or network
request is performed.

## Final results

Final run: `reps=11`, `cpu_pin=0`, 2026-12-27T21:43:06Z. Medians with p95 in
parentheses. All metrics and TUI samples completed without errors.

| Metric | harness | reference-a | reference-b | reference-c | Winner |
|---|---:|---:|---:|---:|---|
| `version_warm_ms` | 0.189 (0.234) | 0.187 (0.249) | 4.992 (5.050) | 259.125 (265.727) | reference-a (tie) |
| `version_fresh_home_ms` | 0.184 (0.228) | 0.205 (0.250) | 5.196 (5.272) | 258.785 (261.913) | harness |
| `help_warm_ms` | 0.174 (0.200) | 0.196 (0.254) | 5.046 (5.100) | 289.809 (299.565) | harness |
| `tui_first_frame_ms` | 4.367 (4.565) | 6.045 (6.705) | 6.805 (7.093) | 334.061 (339.424) | harness |
| `tui_input_redraw_ms` | 0.671 (0.999) | 116.002 (117.462) | 2.074 (2.201) | 1.704 (2.522) | harness |
| `tui_idle_rss_kib` | 4716 (4716) | 13372 (13376) | 10272 (10300) | 95504 (96132) | harness |
| `binary_size_bytes` | 2007024 | 18405032 | 300897 | 123738288 | reference-b |

Winners: harness 5, reference-a 1, reference-b 1, reference-c 0. Fastest-set
(within 5%): harness 6, reference-a 1, reference-b 1, reference-c 0.
`version_warm_ms` is a statistical tie (reference-a 0.187 vs harness 0.189 ms,
both in the fastest set); harness leads every other metric except binary size.

## Hillclimb: historically recorded dynamic build -> final static-musl build

> **Baseline provenance caveat:** the baseline column is a **historical,
> unverified median-only snapshot** from an earlier dynamic PIE glibc harness
> (stripped, 1,894,584 bytes). Its raw samples, per-metric interleaving
> orders/seeds, capture timestamp, and baseline binary SHA-256 were not
> retained, so baseline values are directional context only and cannot be
> audited from this repository. `evidence/benchmarks/agents-hillclimb.json`
> labels the baseline section `historical_unverified_median_snapshot`.
> Only the final build is backed by auditable raw evidence in
> `evidence/benchmarks/agents-final.json`.

Final uses a static-musl harness (stripped, 2,007,024 bytes, SHA-256
`030f16d9606f82d49cbe722da596956ce4dcbba3a4b2d90b5ae17c93e1cbcb60`); its
reported medians, raw samples, interleaving orders, and per-metric seeds are
recorded in `evidence/benchmarks/agents-final.json`. Both runs used the same
external manifest labels and described methodology, but only final raw
samples/orders were kept.

| Metric | Historical baseline median (unverified) | Final harness median | Change |
|---|---:|---:|---:|
| `version_warm_ms` | 1.142 | 0.189 | -83.43% (6.033x faster) |
| `version_fresh_home_ms` | 0.982 | 0.184 | -81.29% (5.345x faster) |
| `help_warm_ms` | 1.028 | 0.174 | -83.09% (5.913x faster) |
| `tui_first_frame_ms` | 11.755 | 4.367 | -62.85% (2.692x faster) |
| `tui_input_redraw_ms` | 1.077 | 0.671 | -37.67% (1.604x faster) |
| `tui_idle_rss_kib` | 6312 | 4716 | -25.29% (1.338x lower) |
| `binary_size_bytes` | 1894584 | 2007024 | +5.93% (0.944x) |

Notes:

- **Static-musl build:** relative to the historical unverified baseline
  medians, removing the dynamic loader (`BIND_NOW` PIE + libc startup) cut CLI
  version/help latency from ~1 ms to ~0.2 ms (~5.3-6.0x faster), matching or
  beating reference-a and lifting harness from 3 wins to 5 wins (6 in the 5%
  fastest set). Static linking cost 5.93% in binary size (2,007,024 bytes) and
  is the only metric not won by harness; reference-b remains much smaller
  (300,897 bytes).
- **TUI:** first frame, input redraw, and idle RSS are best in class in the
  final auditable run. Idle RSS improved from the historical unverified
  6312 KiB baseline to 4716 KiB, first frame from 11.755 ms to 4.367 ms, and
  input redraw from 1.077 ms to 0.671 ms; no final TUI session errors occurred.
- **Caveat:** reference-a input redraw (~116 ms) measures a cursor-query plus
  coalescing timer in its PTY path; query-only chunks are answered and
  excluded, so the visible repaint is what gets timed. This is stable across
  runs rather than noise.
- **Host variance:** p95 on sub-millisecond CLI metrics can spike by a few ms
  under host contention; medians are stable. Fresh-HOME uses a warm page cache
  (fresh config state, not cold cache).
