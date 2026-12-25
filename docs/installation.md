# Installation

HarneSSS targets **Linux x86-64-v3 (glibc)** only. macOS, Linux arm64, and Windows builds are not claimed and have no CI/release jobs yet.

## Prerequisites

- **Blood `0.0.23`** and its matching precompiled std-store (the `blood` binary and `std-store/` directory must stay together). `workspace.blood` pins `toolchain: "0.0.23"`; `toolchain.lock` records the pinned `linux-x86_64` release archive digest verified by CI; `package.lock` pins all 10 source dependencies.
- **Clang 16+** (`$BLOOD_CC` may point to a specific compiler) and the system C toolchain/libc required by Blood.
- **Python 3** (integration tests, benchmark/evidence tooling).
- Host tools for classic/conformance paths: `rg` (ripgrep ≥ 14), `fd` (≥ 10.5.2), `jq`, `fzf`, `git`, `curl` (≥ 8), and `tokei` for LOC reports. The native core alone does not require `rg`, `fd`, `jq`, `fzf`, or `git`.
- Linux `x86-64-v3` CPU (AVX2/BMI2 etc.), as required by the Blood compiler/runtime.

For CI and reproducible installs, use the pinned Blood release archive and verify `SHA256SUMS.txt` (the workflow in [ci.md](ci.md) does this). `package.lock` pins all 10 Blood source dependencies by URL, commit `f3fc22cb0beab5bef698feaf274a7d472deb61af` (tag `v0.0.23`), and `blake3:` hash; run `blood pkg why NAME` to inspect them.

## Build the release binaries

From the repository root:

```sh
blood check
blood test --timeout 20
blood build --lto thin --opt 3 harness.app.main -o harness
blood build --lto thin --opt 3 harness.runtime.main -o harness-runtime
blood build --lto thin --opt 3 harness.manager.main -o harness-manager
blood build --lto thin --opt 3 harness.acp.main -o harness-acp
blood build --lto thin --opt 3 harness.native.main -o harness-native
```

Entry points and sizes:

| Binary | Entry | Role | Gate |
|---|---|---|---|
| `harness` | `harness.app.main` | Thin launcher/routes/status; hops to manager/runtime/ACP | ≤ 2,097,152 bytes |
| `harness-runtime` | `harness.runtime.main` | TUI, headless `ask`/`resume` | ≤ 2,162,688 bytes |
| `harness-manager` | `harness.manager.main` | Installer, doctor, catalog, extensions, content, web-search | uncapped |
| `harness-acp` | `harness.acp.main` | ACP v1 stdio server | ≤ 2,097,152 bytes |
| `harness-native` | `harness.native.main` | Native search/delegation helper | uncapped |

Helper binaries used by backend/plugin conformance and installed catalog plugins are built from their own entries: `harness.find.main` → `harness-find`, `harness.find_fd.main` → `harness-find-fd`, `harness.json.main` → `harness-json`, `harness.json_jq.main` → `harness-json-jq`, `harness.pick.main` → `harness-pick`, `harness.pick_fzf.main` → `harness-pick-fzf`, `harness.diff.main` → `harness-diff`, `harness.web_search.main` → `harness-web-search`, `harness.plugin_echo.main` → `harness-echo`. `bench/gates.sh` builds all of them with `--lto thin --opt 3` and verifies curated catalog artifacts.

Keep the binaries as siblings in one directory (for example the repository root or an install directory); the launcher resolves fixed sibling names rather than `PATH` names. For a clean user install, put the sibling binaries on a private path and invoke `harness` by absolute path or put that directory first in `PATH`.

## Clean-HOME installation

Verify a fresh configuration without touching your real XDG state:

```sh
clean=$(mktemp -d)
mkdir -p "$clean/home" "$clean/config" "$clean/state" "$clean/tmp"
env -i PATH="$PWD:/usr/local/bin:/usr/bin:/bin" \
  HOME="$clean/home" XDG_CONFIG_HOME="$clean/config" \
  XDG_STATE_HOME="$clean/state" TMPDIR="$clean/tmp" LANG=C.UTF-8 \
  ./harness install --dry-run --json --profile recommended
env -i PATH="$PWD:/usr/local/bin:/usr/bin:/bin" \
  HOME="$clean/home" XDG_CONFIG_HOME="$clean/config" \
  XDG_STATE_HOME="$clean/state" TMPDIR="$clean/tmp" LANG=C.UTF-8 \
  ./harness install --yes --json --profile recommended
env -i PATH="$PWD:/usr/local/bin:/usr/bin:/bin" \
  HOME="$clean/home" XDG_CONFIG_HOME="$clean/config" \
  XDG_STATE_HOME="$clean/state" TMPDIR="$clean/tmp" LANG=C.UTF-8 \
  ./harness doctor --json
```

`harness` requires an absolute `HOME` or `XDG_CONFIG_HOME` (and `HOME`/`XDG_STATE_HOME` for sessions). The installer writes its private config under `$XDG_CONFIG_HOME/harness/installer/config.json`; `doctor` and `status --json` are then available. See [profiles.md](profiles.md) and [troubleshooting.md](troubleshooting.md).

## Dependencies and store

- `package.lock` is the source-dependency pin list (10 entries; see [security.md](security.md)).
- The Blood compiler/std-store (`~/.blood` or the CI-installed directory) is **not** vendored in this repository; `toolchain.lock` pins the official `blood-0.0.23-linux-x86_64.tar.gz` archive SHA-256, CI verifies it against both the release `SHA256SUMS.txt` and `toolchain.lock`, and checks `blood --version`. Local builds must use the same Blood `0.0.23` release archive.
- Blood `0.0.23` stores workspace caches under the user cache (`~/.cache/blood` or `$BLOOD_CACHE_DIR`) instead of `<repo>/.blood/`; legacy repository-local `.blood/` directories are ignored. Set `BLOOD_DB` if an explicit store location is required.
- If a fresh environment reports a missing package provenance receipt, run `blood pkg fetch` with the same XDG/store environment used for the build (or use the pinned CI store).
- Releases are Linux x86-64-v3 only; no bootstrap downloader or network artifact fetch is implemented.
