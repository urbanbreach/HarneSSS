# Phase 13 Code Mode language corpus and hostile confinement

Command:

```sh
python3 tests/codemode_integration.py ./harness-codemode ./harness-tool
```

`tests/codemode_integration.py` now runs **52 checks**, including a language
corpus and hostile escape probes through the real `harness-codemode --code ...
--json` entry.

Language coverage verified:

- `return`, final-expression value, and top-level `await`
- `async` functions, `await`, `Promise.resolve`/`Promise.all`, `.then`
- classes, inheritance, `super`, getters, and static methods
- generators with `yield` values resumed through `next(value)`
- `Map`, `Set`, iterators, `for...of`, spread
- `ArrayBuffer`, TypedArrays, `DataView`, `Buffer.from(...).toString(...)`
- `JSON.parse`/`JSON.stringify`
- RegExp literals, flags, `replace`, `exec`
- `try`/`catch`/`finally`, thrown `Error` and thrown object values

Hostile/confinement coverage verified (all through the real helper):

- `fetch`, `process`, `setTimeout`, `setInterval`, `window`, `document`,
  `WebAssembly`, `eval` are absent (`typeof` → `undefined`).
- `require('fs')`, `require('http')`, `require('child_process')`, and
  `import('fs')` fail closed with the runtime's "doesn't provide it" error.
- `Function('return 1')` and the prototype/constructor escape
  `({}).constructor.constructor(...)` are blocked.
- `Object.getOwnPropertyNames(globalThis).length` is `0`, so no ambient globals
  are injected by the host layer.
- Hostile probes create no files; only the empty `.harness` state directory
  exists (the helper creates it for bounded-output/counter paths; the counter
  file is removed after every run).

Tool permission confinement remains covered by the same suite's `harness-tool`
bridge checks: `bwrite` is denied without `--yes`, approved with `--yes`,
outside-workspace paths fail closed, tool-call caps are enforced, and denied
writes have no file effect.

Remaining for the `codemode` language-model-tool parity row: exposing this
confined runtime as a model-callable tool (owned by `codemode.component`); the
language and hostile escape requirements are satisfied.
