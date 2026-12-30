# Platform support

HarneSSS currently claims **Linux x86-64-v3** as its supported runtime
platform. The baseline uses Linux descriptor-relative no-follow filesystem
operations, process-group and signal cleanup, a POSIX PTY, fixed host tools,
and `/usr/bin/env`.

## Capability probes and isolated configuration

`core/platform/platform.blood` (`harness.platform`) adds pure platform
classification and configuration probes so Linux-v3 assumptions are explicit
and testable without pretending another host ran:

- Platform classification: Linux x64, Linux arm64, macOS arm64, Windows x64,
  Termux/Android, and unknown. The live probe reads target OS, host
  architecture, and Termux environment markers (`TERMUX_VERSION`, Termux
  `PREFIX`).
- Path rules: host path flavor selection, join/normalize/absolute helpers,
  case sensitivity reporting, Windows reserved device names (`CON`, `PRN`,
  `AUX`, `NUL`, `COM1..9`, `LPT1..9` with extensions/trailing dots/spaces),
  component character rules, and reparse-point reporting.
- Shell configuration: POSIX `/bin/sh -c`, Windows `pwsh -NoLogo -NoProfile
  -NonInteractive -Command`, and WSL mode detection from `WSL_DISTRO_NAME`.
- Process cleanup and PTY capability names: POSIX process groups, Windows Job
  Objects, ConPTY, Termux PTY, and unknown hosts.
- Clipboard probing: internal/OSC 52 availability (disabled for SSH sessions,
  the Linux console, and the macOS terminal without OSC 52), candidate native
  text backends per platform, Termux API backend selection, and an explicit
  contract that clipboard image transfer is unsupported.
- Terminal graphics probing: detection of graphics-capable terminal protocols
  (inline-image escape, sixel, graphics command escape), environment
  signatures, and whether a multiplexer requires passthrough.

`core/platform/platform.blood` also provides a stable JSON capability document
via `probe_json(platform, env)`; `core/platform/platform_tests.blood` tests
every claimed platform's pure classification/configuration and live probe on
any host.

These probes do not claim that platform behavior was executed on another OS.
Only the Linux x86-64-v3 live probe and scoped Linux suites run on the local
verification host.

## Per-platform status

| Target | Probe/configuration | Executed on host | Remaining gaps |
|---|---|---|---|
| Linux x86-64-v3 | Complete baseline probes | Yes: platform, process, PTY, shell, TUI, installer, self-update suites | None for the claimed Linux x86-64-v3 baseline. |
| Linux arm64 | Pure classification, path, shell, cleanup, PTY, clipboard, graphics probes | No | No arm64 host/runner; no pinned arm64 Blood toolchain digest; release archive and clean-room install absent. Local cross-command compilation reaches the link step but fails without target CRT/libc (`crtbeginS.o`, `-lgcc`); see evidence. |
| macOS arm64 | Pure classification plus macOS pbcopy/PTY/path probes | No | No macOS runner, toolchain digest, PTY/path suite execution, clean-room install, or release packaging. |
| Windows x64 | Pure PowerShell/WSL shell config, Job Object, ConPTY, path rules, reserved-name handling | No | No Windows runner/toolchain digest. `core/tools/shell.blood` still invokes `/bin/sh`; PowerShell execution, job-object cancellation, reparse-point/reserved-name enforcement in file tools, Windows PTY input, and packaging are not wired/tested. |
| Termux/Android | Termux environment detection, text clipboard API selection, image clipboard refusal | No | No Termux runner or pinned toolchain. Shared-storage access, Termux:API clipboard command integration, text/file/shell behavior on Android, and installer packaging are not implemented or tested. |

### Termux/Android notes

Termux runs on Android with a POSIX userland at a private prefix. Shared
storage is exposed only after `termux-setup-storage` creates the conventional
`~/storage/shared` symlink to `/storage/emulated/0`; the probe reports both
locations and does not assume the symlink exists. File tools use ordinary
POSIX paths and cannot bypass Android scoped-storage restrictions.

Clipboard text integration targets the Termux:API commands
`termux-clipboard-set` and `termux-clipboard-get` (provided by the Termux:API
app and `termux-api` package). The existing internal clipboard and OSC 52
fallback remain available when the terminal supports them. Clipboard **images**
are explicitly unsupported through these text-only commands, and no Android
image paste path is claimed. None of this has been executed on a Termux host
yet; the probe and this documentation only declare the intended integration.

### Windows notes

The Windows probe reports PowerShell mode (`pwsh -NoLogo -NoProfile
-NonInteractive -Command`), WSL mode when `WSL_DISTRO_NAME` is present,
Job Object cleanup, ConPTY, case-insensitive paths, reserved device names, and
reparse-point handling. These are configuration/probe outputs only: the
current shell tool still uses the POSIX `/bin/sh` launcher, and Windows path
and PTY tests have not run. Native Windows execution mode remains blocked.

### Terminal image protocol support (Linux x86-64 row)

The terminal capability probe reports when the attached terminal advertises an
inline image protocol and whether a multiplexer requires passthrough. The TUI
host loop consumes that probe and emits bounded payloads through `app/ui/imageemit.blood`:
kitty APC graphics (base64 chunks <=4096 bytes), iTerm2 inline OSC 1337 with
cell geometry, and sixel from a bounded first-party PNG decoder and 3-3-2 palette
quantizer. `HARNESS_IMAGE_PROTOCOL=apc|inline|sixel|none` and `/image` override
selection; `/image clear` removes placement; auto-detected protocols refuse
tmux/screen/mux passthrough unless explicitly overridden; malformed rasters and
oversized payloads fail closed. Regular inline mode suppresses image emission.

## CI matrix

`scripts/packaging/platform-matrix.json` declares lanes for Linux x64, Linux
arm64, macOS arm64, Windows x64, and Termux aarch64 with pinned Blood version
`0.0.28`, expected toolchain archive names, runner labels, probe expectations,
test lists, and explicit blockers. `.github/workflows/ci.yml` runs the Linux
x64 baseline lane (full gate, platform probe, matrix validation) and exposes a
separate `platform-lanes` job gated by the repository variable
`HARNESS_PLATFORM_MATRIX=true`.

Extra lanes fail closed until an operator supplies a pinned SHA-256 digest in
`BLOOD_SHA256_<PLATFORM>` (or the lane metadata) and provides the runner. No
digest or release archive is invented here. `scripts/packaging/platform-lane.py`
runs toolchain check, platform tests, probe build/check, core binary builds,
and a clean-home installer smoke on the runner; packaging beyond the existing
Linux release archive remains unsupported for non-Linux platforms.

## Local verification

See `evidence/phase16/platform-matrix.json` and
`evidence/phase16/platform-and-update.md` for the measured Linux host facts,
probe/test results, cross-target limitations, and explicit external-runner
gaps. GitHub-hosted workflow runs were queued awaiting runner assignment at
release time; Termux runner execution was unavailable.
