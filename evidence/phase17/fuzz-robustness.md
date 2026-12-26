# Phase 17 fuzz, hostile-input, and independent review record

## Fuzz and seeded property lanes

Commands run against the current workspace:

```sh
BLOOD_TEST_TIMEOUT_MS=60000 blood test -k fuzz --fuzz 30s
BLOOD_TEST_TIMEOUT_MS=60000 blood test -k property --seeds 4
```

Results:

- Fuzz lane: `listed=0 picked=8 executed=8 passed=8 failed=0 skipped=0 refused=0`.
  - `harness.tools.fuzz search encoding validator rejects NUL-terminated bytes without trapping`: 177,684 cases, 118 corpus entries, 1,076 edges.
  - Additional fuzz targets exercised the same lane with up to 445,168 cases (search encoding, walk parsing, line rendering, and tool argument paths).
- Seeded property lane: `listed=0 picked=15 executed=15 passed=15 failed=0 skipped=0 refused=0` with 4 seeds per property.
  - Example: `walk components are nonempty lexical leaves` (4/4 cases).

The lanes are bounded-time (30 s fuzz, 4 seeds/property) and run in the VM lane without external dependencies. No sanitizer instrumentation or OS sandbox isolation is claimed; parser/property coverage is the supplement to the hostile-input and permission-bypass integration matrices (`tests/capability_integration.py`, `tests/acp_integration.py`, `tests/content_runtime.py`, `tests/mcp_integration.py`, `tests/codemode_integration.py`, `tests/auth_integration.py`, `tests/installer_integration.py`).

## Independent review

An independent read-only security review covered MCP client/config handling, Code Mode file/helper handling, project config/trust gates, launcher delegation, and auth/session output. Findings and resolution:

| Finding | Severity | Resolution |
|---|---|---|
| MCP stdio secrets passed as `/usr/bin/env` argv; HTTP headers passed as curl argv | Medium | Stdio env now flows through `Command.env`; HTTP headers/session/protocol are staged in a mode-0600 temp file passed as `curl --header @path`; CLI `mcp add --env/--header` argv exposure remains documented low residual. |
| MCP HTTP response capture and stdio cleanup could drain unbounded output | Medium | HTTP response capture bounded to 8 MiB with child abort; stdio cleanup uses `child.abort()`; `${cmd:...}` and Code Mode helper capture use bounded reads and reject truncation. |
| Project MCP entries could be persisted into user config by mutating commands | Medium | Mutations load user config only; project entries are override-only (`enabled`/`timeout_ms`) and full project collisions with user servers fail closed. |
| MCP curl lacked hardened flags/fixed env; expanded URL not revalidated | Low | Fixed `/usr/bin/env -i` environment and `--disable`, `--globoff`, `--noproxy`, `--max-redirs 0`, `--proto =https,http`, timeout derived from config; expanded URL revalidated before use. |
| Server-controlled negotiated `protocolVersion`/session ID could inject header lines | Low | Values must be non-empty single-line printable ASCII tokens before being reused; invalid negotiated values fail closed/fall back without reuse. |
| Code Mode `.harness` could be symlinked; counter/full-output files followed existing symlinks | Low | `.harness` lstat must be a real directory; writes use 0600 private helpers; direct symlink bypasses removed. Narrow same-user TOCTOU window remains documented. |
| Project `.harness` symlink not rejected | Low | Project MCP loading now lstat-checks `.harness` for a real directory and rejects symlinks/non-directories. |
| Relative `HARNESS_MANAGER` slash paths | Low | Relative slash/empty paths are rejected; both callers fail closed. |
| `auth check` could print raw model control characters | Low | Settings and login validation require printable ASCII model identifiers (`0x21..0x7e`). |

Delta re-review confirmed all prior findings resolved or materially mitigated, with **no new blocker, high, or medium findings**. Remaining low residuals are recorded in `docs/security.md`: CLI `mcp add --env/--header` process argv exposure, narrow Code Mode `.harness` TOCTOU windows, and time-based MCP temp header filenames (mode 0600, cleaned on structured return).

## Current-state checks after fixes

- `python3 tests/mcp_integration.py ./harness` → **78 checks** passed, including negotiated header-injection rejection.
- `python3 tests/installer_integration.py ./harness` → **167 checks** passed; `tests/installer_wizard_pty.py` passed.
- `blood check --all-errors` → `ok`; `blood test --timeout 60` → **493 passed, 0 failed**.
- `blood lint` → exit 0.
- Contract/parity verifier and mirror check → **130 rows, 0 failures / 0 mismatches**.
- `(cd catalog && sha256sum -c SHA256SUMS)` → **4/4 OK**; `toolchain.lock` and `package.lock` present.
