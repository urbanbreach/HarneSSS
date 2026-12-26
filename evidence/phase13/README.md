# Phase 13 Code Mode evidence

Pure-Blood Psychoscript core and its upstream core conformance tests are
vendored under `vendor/psychoscript` (MIT, upstream commit
`336a8a58be83523a3045b5095ba48cc81cdfa249`). Its only dependency is Blood's
pinned pure-Blood `regex` package. The vendored core has no FFI and uses no
external JavaScript runtime. `vendor/` is an optional component outside the
core LOC/binary budgets. See [psychoscript-pin.md](psychoscript-pin.md) for the
pinned corpus digests and conformance results.

`codemode/` builds the optional helper `harness-codemode` (4,335,504 bytes
release, `--lto thin --opt 3`):

- `--code TEXT` or `--script FILE` evaluates a JavaScript-subset script with
  Psychoscript's pure VM.
- Host globals: `tool(name, args)` bridges to `harness-tool tool ... --json`
  with the selected workspace; nested tool calls require `--yes` (otherwise the
  normal `ERROR permission denied` path is returned); `log(text)` writes to
  stderr so stdout stays clean; `text(value)` stringifies values explicitly for
  model-visible output; console/log capture is surfaced (JSON logs array,
  non-JSON stderr); `toolResult(name,args)` returns structured
  ok/content/isError/uncertain/error objects; `image(source,mimeType)` returns a
  structured image marker; `store(key,value)` and `load(key)` persist
  branch-scoped JSON session entries; non-JSON output beyond 64 KiB is bounded
  with a head/tail marker and full output file path.
- JSON result mode, bounded timeout, step budget, heap, source, and output
  limits, deterministic error output.
- No core startup or memory cost when the helper is absent.

Verification run:

```sh
blood check --all-errors
blood build --lto thin --opt 3 harness.codemode.main -o harness-codemode
python3 tests/codemode_integration.py ./harness-codemode ./harness-tool
```

Observed: Code Mode integration checks passed, including model-tool schema
gating by installer selection, approval denial, and confined helper execution
through the sibling binary, plus a 100 ms
infinite-loop bound (terminated by step budget), a denied write without
`--yes`, `text()` stringification, structured `toolResult()` success/denial,
`image()` markers, console capture, large-output head/tail truncation with
a verified full output file, explicit step budgets, a per-run tool-call cap with
counter cleanup, and branch-scoped `store`/`load` persistence, deletion,
rollback on failed runs, and fail-closed handling of corrupt or symlinked
stores. The helper is now registered as the gated `codemode` model tool; see
[component-budget.md](component-budget.md) for latency/RSS measurements and
absent-component startup checks. Host calls route through the shared tool permission path with
mode-0600 audit records and secret redaction; timeouts abort the helper and clean
descendant process trees. Model classifier/image APIs and extension-provided host
functions remain open in `docs/parity.json`.
