# Share and export

Implemented:

- `harness share --session NAME|PATH [--format md|jsonl|html] [--output FILE | --destination URL] [--theme NAME] [--yes] [--json]`
  - Local bundles are written mode-0600 via atomic staging.
  - Known provider secrets are redacted (`[REDACTED]`); bundles containing private-key
    headers or Authorization/api-key header markers are refused.
  - Bundles over 2 MiB fail closed.
  - Network destinations must validate as HTTPS or exact loopback HTTP and require
    explicit `--yes` (exit 3 without it); upload uses fixed-host curl `PUT` with
    scrubbed env, redirects disabled, 30 s deadline, and 64 KiB response cap.
    Optional `HARNESS_SHARE_TOKEN` is written to a mode-0600 temporary header
    file (never argv) and removed on exit.
- `harness --export FILE --session NAME|PATH [--format md|jsonl|html] [--theme NAME]`
  routes through the existing export CLI.
- TUI `/export FILE.jsonl` and `/export FILE.html` emit JSONL/HTML transcript rows;
  `/share` remains a local bundle with size bound and secret-marker refusal and
  directs remote sharing to `harness share`.

Verified:

- `python3 tests/share_integration.py ./harness` — local redaction, mode 0600,
  JSON summary, default bundle path, secret-marker refusal, bad args/URL/session,
  network `--yes` denial with no request, approved PUT with Bearer token, server
  failure, temporary-file cleanup, and no secret in uploaded body.
- `python3 tests/export_integration.py ./harness` — top-level `--export` HTML/JSONL
  plus existing export checks.
- `blood test app/ui/sessions_tests.blood` — Markdown/JSONL/HTML `/export`, local
  `/share`, secret-marker refusal, and URL rejection.
