# Benchmark methodology evidence (Phase 17)

`bench/compare.py` plus `bench/runner.c` measure equivalent non-network
commands (`--version`, `--help`, and fresh-HOME `--version`) with interleaved
randomized ordering, pre-flight output/exit verification on every run,
single-CPU affinity, warm page-cache accounting, host/toolchain build metadata,
and variance/percentile reporting. HarneSSS-only `status --json` is recorded
separately as a non-comparative absolute measurement.

The latest measurement summary is in `current-run.md` (same procedure, current
binaries). The pinned run recorded in `summary.json`, `run-metadata.json`, and `gates.json`
used 30 measured repetitions per command (30 fresh-HOME repetitions), held
all four local binaries to the same CPU pin, verified stdout/stderr hashes and
exit codes for every measured run, and passed all enforced HarneSSS startup
gates. Reference binaries are labeled `reference-a`, `reference-b`, and
`reference-c`; their local paths and manifests remain outside the repository
by policy. No cold page-cache claim is made (fresh-HOME uses a warm page cache).

Verification commands:

```sh
HARNES_REF_ROOT=/tmp/harnes-refs HARNES_RUNNER=/tmp/harnes-refs/runner \
  HARNES_RESULTS=/tmp/harness-bench python3 bench/compare.py 30
```

The benchmark scripts themselves live in `bench/compare.py`, `bench/runner.c`,
`bench/cpu_state.py`, `bench/idle_rss.py`, `bench/cold_cache.py`, and
`bench/gates.sh`; `tests/core_reachability.py` and the startup gates verify
binary caps and output hygiene.
