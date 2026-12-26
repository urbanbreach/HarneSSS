# Current benchmark run (warm page cache)

Command:

```sh
HARNES_REF_ROOT=/tmp/harnes-refs HARNES_RUNNER=/tmp/harnes-refs/runner \
  HARNES_RESULTS=/tmp/harness-bench-current python3 bench/compare.py 30
```

Host: Linux x86-64, Blood `0.0.23 (#304e45c1, store vintage #ce5d0f30)`, 30
repetitions per workload, interleaved randomized ordering, single-CPU pinned,
warm page cache (fresh-HOME uses a warm page cache), every run output-hash
verified. Reference labels match `summary.json` in this directory
(`reference-a`, `reference-b`, `reference-c`).

| workload | tool | median ms | p95 ms | median max RSS KiB |
|---|---|---:|---:|---:|
| `--version` | harness | 0.302 | 0.401 | 2,470 |
| `--version` | reference-a | 263.971 | 295.140 | 91,628 |
| `--version` | reference-b | 0.207 | 0.257 | 1,920 |
| `--version` | reference-c | 4.829 | 4.983 | 2,242 |
| `--help` | harness | 0.311 | 0.375 | 2,460 |
| `--help` | reference-a | 300.828 | 328.630 | 93,362 |
| `--help` | reference-b | 0.202 | 0.243 | 1,648 |
| `--help` | reference-c | 4.853 | 5.083 | 2,376 |
| fresh-HOME `--version` | harness | 0.321 | 0.423 | 2,470 |
| fresh-HOME `--version` | reference-a | 272.868 | 297.528 | 91,902 |
| fresh-HOME `--version` | reference-b | 0.205 | 0.250 | 1,920 |
| fresh-HOME `--version` | reference-c | 5.010 | 5.109 | 2,234 |
| `status --json` (absolute) | harness | 0.316 | 0.358 | 3,240 |

Enforced HarneSSS gates: **PASS** for `version`, `help`,
`status_populated`, and `version_fresh_home`. HarneSSS is slower than
`reference-b` by ~0.10 ms on these micro-startup workloads and faster than
`reference-a` by ~870x and `reference-c` by ~16x; all comparisons are limited to
equivalent `--version`/`--help` invocations and do not claim model or feature
workload equivalence.
