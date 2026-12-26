# Phase 9 secret command API keys

`app/config.blood` resolves `api_key` values beginning with `!` through
`/bin/sh -c` with a 10-second command timeout and bounded 8 KiB capture. Trimmed
stdout must be one non-empty UTF-8 line ≤4096 bytes; nonzero exit, empty output,
multiline output, truncation/timeout, or non-UTF-8 output fails closed with an
actionable `Denied` diagnostic. The config/env command text is preserved; only
the resolved key is written to the mode-0600 provider header file. Provider
environment variables still override config keys; provider-specific env keys
are preferred as before.

## Verification

- `blood test app/credentials_tests.blood` → 3 picked / 3 passed (includes the
  new "secret command API keys resolve and fail closed" test): resolves
  `!printf 'secret-from-command\n'` to `secret-from-command`, writes the private
  header with the resolved key, and rejects nonzero, multiline, and empty
  commands with explicit errors.
- `python3 tests/auth_integration.py ./harness` → 24 checks passed: CLI
  `print-api-key` resolves a secret command while config keeps `!printf`, the
  header contains the resolved key, and a failing `!exit 9` command reports
  `exited nonzero` on stderr without echoing any secret.
- Secret values are never placed in process argv, request headers are passed to
  curl via `--header @file`, and resolved keys flow through existing redaction.

## Live check

Current binaries with an isolated mode-0600 config whose `api_key` is
`!printenv STENCIL_API_KEY` and the key supplied only through the command's
environment: `harness --provider deepseek --model deepseek/deepseek-v4.1-flash
--thinking low --yes --json --no-session "Reply with exactly MIT"` returned
exit 0, `done` text `MIT`, one usage event, empty stderr, and only mode-0600
config/header files in config state. The config retains the command text; the
resolved credential is only in the private header.

## Boundaries

- The config file is user-trusted mode-0600 state; `!command` intentionally
  executes a user-configured shell command. TUI resolves at startup and reloads
  only on explicit credential changes; one-shot CLI/launcher runs resolve once
  per provider load.
- Output is capped to a single line; multiline secrets are rejected rather than
  silently truncated.
