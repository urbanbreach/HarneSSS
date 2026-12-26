# Code Mode limits, redaction, audit, and cancellation

`harness-codemode` enforces the VM and host bounds documented in `docs/parity.json`:
wall timeout, step budget, heap, source/output/result bytes, arrays/objects/strings/value depth,
and a per-run host tool-call counter that is removed after the run.

## Audit and redaction

- Every host tool call appends a compact JSONL record to `.harness/codemode-audit.ndjson`
  (mode 0600, bounded at 900000 bytes, no-follow regular-file reads before rewrite):
  tool name, approval flag, redacted argument preview (512 chars), elapsed milliseconds,
  status (`ok`, `error`, `permission_denied`, `limit_exceeded`, `timeout`, etc.), result size,
  and uncertainty flag.
- Tool output and audit argument previews pass through the shared session redactor using
  secret-like environment values (`*_KEY`, `*_TOKEN`, `*_SECRET`, `*_PASSWORD`), capped at 64
  distinct values. Secret values never appear in returned output or audit lines.
- Host tools still execute through the shared `harness-tool` permission path; this helper does
  not write files, run shell commands, or call capabilities directly.

## Process cleanup

- Tool helpers are resolved without PATH lookup: an absolute runtime is validated (`resolve` +
  regular executable stat) and a bare runtime must be a fixed sibling of `harness-codemode`.
- The helper runs in its own process group with a capability token. On timeout, read failure,
  or abort, Code Mode walks `/proc` parent links to freeze (`SIGSTOP`) and then `SIGKILL`
  every descendant, performs the token sweep (also covering inherited capability tokens), and
  aborts the child handle. The script deadline is enforced across the whole host call, so a
  long-running nested shell is interrupted at the script timeout rather than waiting for the
  helper's own timeout.
- Timeout/cleanup failures return explicit `uncertain: true` results.

## Verification

```sh
blood build --lto thin --opt s harness.codemode.main -o harness-codemode
python3 tests/codemode_integration.py ./harness-codemode ./harness-tool
```

The integration suite covers fixed-sibling resolution outside PATH, secret redaction in output
and audit records, mode 0600 audit creation, structured audit metadata, and timeout cleanup of
a nested background shell process. The existing 72+ store/language/confinement checks continue
to pass.
