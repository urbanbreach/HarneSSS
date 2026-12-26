# Code Mode component budgets

The helper is built as a separate optional binary linked against vendored pure-Blood
Psychoscript. Core launchers/runtimes do not link Psychoscript, and the model tool
schema is present only when the installer selects `codemode` (or a caller supplies
the capability explicitly).

## Measured component behavior

Measured with `bench/runner.c` (20 repetitions each, fresh temp workspace/config,
runner-internal wall time includes runner overhead, max RSS is child peak RSS).

| Workload | Median wall | p95 wall | Median RSS | Max RSS |
|---|---:|---:|---:|---:|
| `harness-codemode --code 'return 1+1;' --json` | 2.574 ms | 3.418 ms | 6,408 KiB | 6,592 KiB |
| `harness-codemode --code "return tool('bread',{path:'LICENSE'});" --json` | 3.267 ms | 4.659 ms | 6,524 KiB | 6,852 KiB |
| `harness-tool list --json` with `codemode=off` | 1.266 ms | 1.457 ms | 2,664 KiB | 2,888 KiB |
| `harness-tool list --json` with `codemode=native` | 1.460 ms | 1.749 ms | 2,664 KiB | 2,852 KiB |
| `harness --version` | 1.256 ms | 1.444 ms | 2,686 KiB | 2,704 KiB |

Binary sizes at measurement time:

- `harness`: 2,055,424 B
- `harness-runtime`: 3,394,400 B (below 3,407,872 B cap)
- `harness-tool`: 889,208 B
- `harness-codemode`: 4,335,504 B

## Gating verification

- `tests/codemode_integration.py` verifies the `codemode` tool schema is absent
  when the installer selection is `off`, present only when it is `native`, fails
  closed without `--yes`, and runs confined scripts through the sibling helper
  when enabled.
- `harness-codemode` remains optional: no core binary links Psychoscript and no
  helper process starts unless the tool is invoked.
- The installer wizard exposes `codemode` as a selectable capability (`native`
  or `off`); `minimal` and `classic` profiles default it off, while
  `recommended`, `full-parity`, and custom configurations can select it.
