# Platform support

HarneSSS currently supports **Linux x86-64-v3 (glibc)** only. The baseline uses
Linux descriptor-relative no-follow filesystem operations, process-group and
signal cleanup, PTY handling, terminal discovery/capability detection, shell
discovery, and fixed host tools `/usr/bin/curl`, `/usr/bin/sha256sum`, `/bin/sh`,
and `/usr/bin/env`.

Build and test on the supported host with Blood `0.0.23`:

```sh
blood check --all-errors
blood test --timeout 60
# build core and optional helpers (see README / docs/installation.md)
```

Linux x86-64 baseline verification is recorded under `evidence/phase16/`:

- clean-room pinned bootstrap install: `clean-room-install.json` (40 checks)
- capability/process-group/PTY integration: `platform-capability-integration.json`
  (146 checks)
- TUI/terminal/clipboard/platform integration: `platform-tui-integration.json`
- focused platform helper tests: `blood test core/session/session_tests.blood`,
  `blood test core/tools/file_tools_tests.blood`,
  `blood test core/tools/shell_tests.blood`, `blood test app/ui/run_tests.blood`

Image protocol support and cross-platform targets remain open parity work.

CI macos arm64, Linux arm64, Windows, and Termux targets are not claimed or
built. `docs/parity.md` tracks cross-platform and distribution work; do not
deploy or claim unsupported platforms until built and tested there.
