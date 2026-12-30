# Troubleshooting

Start with read-only diagnostics:

```sh
harness doctor --json
harness status --json
blood check --all-errors
blood test --timeout 20
```

Run `blood check`/`blood lint` and the focused suites in [conformance-testing.md](conformance-testing.md) if a command fails. Never edit session logs, extension locks, or installer configs by hand to bypass a refusal; fix the underlying state or start with a clean temporary HOME/XDG to isolate it.

## Installation and configuration

| Symptom | Likely cause / fix |
|---|---|
| `HOME or absolute XDG_CONFIG_HOME is required` / denied state path | Set absolute `HOME` and/or `XDG_CONFIG_HOME`; sessions require `HOME` or absolute `XDG_STATE_HOME`. Relative paths are rejected. |
| `user configuration must have mode 0600` | `chmod 600 "$XDG_CONFIG_HOME/harness/config.json"`; directories/files must be regular, not symlinks. |
| `configuration symlinks are refused` / `.harness symlinks are refused` | Replace symlinked config/`.harness` with real files/directories. |
| `unknown configuration key` | Only the documented keys are accepted. Project config permits `model`, `timeout_ms` only; provider/base_url/api_key/theme/approval belong in user config or environment. |
| `base_url must be an HTTPS URL or loopback HTTP URL without credentials` | Use `https://…` or exact `http://localhost`, `http://127.0.0.1`, or `http://[::1]`; remove userinfo, query, fragment, backslash, or control/whitespace bytes. |
| `a valid model is required` / API key denied | Provide a single-line `model` and `api_key` (≤4096 bytes); environment values cannot be empty or contain newlines. |
| `blood ...` fails with missing package provenance receipt | Run `blood pkg fetch` with the same store/XDG environment as the build, or use the CI-installed pinned Blood + store; verify `blood --version` is `0.0.28`. |
| `harness: recursive manager delegate refused` / runtime/ACP delegate refused | A launcher/manager marker pair was forged or mis-set (`HARNESS_MANAGER_DELEGATING`, `HARNESS_*_DELEGATE_FLAG`, etc.). Unset internal markers; invoke the launcher normally. |

## Installer and backends

| Symptom | Likely cause / fix |
|---|---|
| `harness install` exits with usage/`ok:false` and no writes | Wrong profile/flag/name, unknown capability/backend, or invalid option combination (`--set`, `--plugin id@version`, `--catalog`). Run `--dry-run --json` and inspect `issues`/`items`. |
| Installer doesn't apply unattended | Interactive confirmation requires `--yes`; EOF/decline fails closed. Apply only after reviewing `--dry-run`. |
| `profile-denied` in plan | `minimal` rejects tool backends and plugins; web-search is `off` in every profile and only selectable in `custom` with `web-search=curl`. |
| `network-denied` in plan | Catalog manifest/artifact used a URL or non-local path. Catalog manifest/artifact network locations remain default-denied; the pinned release bootstrap (`bootstrap.sh` + `release.lock`) is the only network installer download. Use local catalog paths. |
| `tool ... missing` / version issue | Install required host tool (`rg` ≥14, `fd` ≥10.5.2 plus GNU `/usr/bin/stat` ≥9.12 for `find`, `jq`, `fzf`, `git` for classic backends) or choose native/minimal/blood-only. |
| `harness-manager is unavailable` | Keep sibling `harness-manager` next to `harness` (and on a fixed path); check executable permissions. Manager-backed commands (install/doctor/extension/content/catalog/web-search/diff/config-defaulted capabilities) require it. |
| Optional capability call returns `ERROR invalid or disabled tool call` or exit 3 | Missing/invalid installer config disables optional capabilities, or backend is `off`; run `harness install` and `doctor`. |
| `doctor` reports plugin/manifest issues | Inspect `harness extension doctor --json`; tampered entries/manifests or invalid lock must be repaired by removing/reinstalling the extension; do not hand-edit lock.json. |
| Backend switch seems ignored | With an installer config present, delegated calls use the recorded default unless `--backend` is explicitly supplied; run `hash -r`/check you're invoking the sibling `harness` and re-run `status --json`. |

## Plugins, network, and trust

| Symptom | Likely cause / fix |
|---|---|
| `project extensions require explicit trust` / `untrusted` | Re-run install with `--trust-project` (project plugins) or use a user-scoped install. Project content also requires `--project WORKSPACE --trust-project` and a matching trust grant. |
| `extension SHA-256 mismatch` / `never match` | Entry bytes differ from manifest `sha256` or the external `sha256sum` check failed. Rebuild/reinstall exact bytes; ensure `/usr/bin/sha256sum` exists and the entry is readable. Do not edit the manifest hash to match corrupt bytes. |
| `extension is disabled or untrusted` / `not installed` | `harness extension enable ID`, install/trust it, or check lock path/mode. Lock JSON is validated strictly. |
| `extension network permission denied; pass --yes` | Network-declaring plugins and any `web-search` capability require explicit approval (`--yes` in CLI, approval in TUI/ACP). |
| `web-search` disabled or denied | Every profile defaults web-search off. Use `custom --set web-search=curl`, set `HARNESS_WEB_SEARCH_BASE_URL` (HTTPS or loopback HTTP, no credentials/query/fragment), and a 0600 regular non-symlink `HARNESS_WEB_SEARCH_AUTH_FILE` with a single `Name: value` header line. Parent symlinks are refused. |
| `invalid: invalid web-search timeout` | `HARNESS_WEB_SEARCH_TIMEOUT_MS` must be an integer 1..10000. Present invalid values fail closed (not silently omitted). |
| `recursive manager delegate refused` from a plugin/path | Do not set `HARNESS_MANAGER_DELEGATING`/`HARNESS_*` markers manually; scrubbed plugin environments should not inherit them except the runtime's own manager marker. |
| Plugin ignores PATH/HOME/env vars | All sidecars run with a fixed minimal environment (`PATH=/usr/bin:/bin`, `HOME=/nonexistent`, `LANG/LC_ALL=C.UTF-8`). Plugins cannot rely on inherited provider keys or custom env; web-search configuration/token/manager marker are the only allowed additions. |
| `extension hook timeout exceeded` / `invalid extension hook decision` | Hook dispatch allows 2 seconds per binding and 10 seconds total, with at most 32 modifications. Malformed decisions fail closed (deny) for deniable events and are ignored for observational events; inspect `harness extension hooks --json` and the sidecar stderr. |
| Extension action callback returns `timeout` or `unsupported extension action` | Action callbacks require an enabled, trusted API v3+ extension declaring `action`. `wait_ms` (max 30,000) only succeeds when a host surface drains the queue and calls `extension_action_complete`; unsupported operations are explicitly rejected/completed with an error. |
| `extension UI is unavailable` / UI request timed out | UI callbacks require an interactive TUI bridge or an RPC client enabling interactive UI. Dialog payload `timeout_ms` is 1–300,000 and `blocked_kind` is empty/`permission`/`question`/`auth`; non-interactive widgets/renderers degrade. |
| Provider/MCP rows missing after install | Network-permission extension provider/MCP metadata is hidden until approved (`--yes` or Auto permission mode); switching to Ask/ReadOnly clears provider-stream approval. Provider metadata is sidecar-free, while auth/login/stream and MCP spawns require approval. |
| `invalid codemode mode` / invalid `codemode.inlineBudget` | Compatible settings accept `codemode.mode` (`on` or `only`) and `codemode.inlineBudget` (integer 1–16,777,216). Invalid values fail settings validation; `only` hides direct tool declarations in favor of `codemode`. |

## Sessions, TUI, and ACP

| Symptom | Likely cause / fix |
|---|---|
| `session name must contain 1..64 characters` / unsupported character | Use only `[A-Za-z0-9_-]`. |
| `session open failed or session state does not match --resume` | The snapshot/log is corrupt, mismatched, or the session doesn't exist. Do not hand-edit; start a new session name or restore from a known-good copy. |
| Interrupted turn asks about uncertain operation | Expected: HarneSSS reports uncertain operations and never replays them; re-run the action explicitly after reviewing. |
| `--resume` rejected without `--session` | Pass both; `harness resume --session NAME PROMPT...` is the normalized shorthand. |
| `permission pending` / TUI command rejected | Answer `y`/`n` for the pending permission first; `/clear` etc. do not bypass a pending decision. |
| ACP client sees `-32601` | Method is outside the supported subset (`initialize`, `session/new`, `session/prompt`, `session/request_permission`, `session/cancel`, `session/load`). Check `initialize` capabilities for advertised scope. |
| ACP stdout parse error | Ensure nothing writes to stdout except ACP JSON lines; use `harness acp`/`harness-acp acp` normally and inspect stderr for diagnostics. |
| TUI appears garbled or colors wrong | Check `TERM`, terminal size, and `HARNESS_THEME`/user `theme`; use a UTF-8 locale. The `theme` setting also accepts `light/dark` to resolve from terminal background preference; `system` chooses light/dark from background luminance with dark fallback. Static/WM mux terminal behavior has tested boundaries recorded in Phase 4 evidence. |
| Project skill or theme not discovered | Ancestor `.agents/skills` are scanned up to the repository root/home; standalone `<name>.md` skills are parsed leniently. Workspace-scoped skills/themes still require an exact trust grant. If `/skill:<name>` commands are hidden, check `enableSkillCommands` in compatible settings. |

## Build, gates, and tooling

| Symptom | Likely cause / fix |
|---|---|
| `code-line ceiling exceeded` | LOC ceiling (200,000 after the release-readiness increment; gate `HARNESS_LOC_LIMIT=200000`) was exceeded; run `bench/loc.py --output /tmp/loc.json` and inspect per-file code counts. Do not delete safety tests to fit. |
| Binary size cap failure | Check `harness` (≤2,883,584 B), `harness-acp` (≤3,670,016 B), or `harness-runtime` (≤6,815,744 B). Build with never/strip? No — run gate/reachability audit and record a measured decision; do not silently change ceilings. |
| Static musl build fails or `musl sysroot did not produce libc.a/crt1.o` | Run `sh scripts/fetch_musl_sysroot.sh` and export its printed path as `BLOOD_MUSL_SYSROOT`; static builds require `--target x86_64-unknown-linux-musl` plus `make`, a C compiler, `tar`, and `curl` or `wget`. If the pinned source download mismatches `d585fd3b613c66151fc3249e8ed44f77020cb5e6c1e635a616d3f9f82460512a`, do not bypass verification. |
| `harness-manager` shows a glibc dynamic interpreter (`/lib64/ld-linux-x86-64.so.2`) | Expected: the manager is intentionally built `--lto full --opt z` (glibc dynamic) so the test-only `extension_integration` `LD_PRELOAD` swap interposer can verify snapshot install/rollback. All other release/helper binaries are static musl; do not add `--target x86_64-unknown-linux-musl` to the manager build. |
| Extension flag rejected as ambiguous / unknown | Use the qualified `--ext.<extension>.<flag>[=VALUE]` form (works on first run without registry/state). Once registered, unqualified `--<flag>`/`--no-<flag>` work only when the name is unique across enabled/trusted extensions; `--no-<flag>` is boolean-only and invalid values exit 2. State lives at `extension-flags/<sha256(workspace)>.json` under the state root and malformed state fails closed. |
| Unqualified extension flag is ignored or collides with a built-in option | Built-in CLI option names (positive and `--no-*` forms) are reserved for the harness parser and never consumed by unqualified extension flags; `--fork` is reserved and value-taking (its value is consumed before flag scanning). Use `--ext.<extension>.<name>` for collisions. The considered built-in list is in [extensions.md](extensions.md). A qualified override of a registered flag must also match the registered boolean/string type (mismatches exit 2 before state write). |
| Extension flag after `--` or flag state written to the wrong workspace | Tokens after `--` are prompt text and are never parsed or stripped. Flag state uses the effective session workspace: `--resume`/`-r`, `--continue`/`-c`, an existing `--session` on auto-resume surfaces, or `--fork SOURCE` resolve to that session's saved cwd (scoped by `--session-dir`); `--no-session` and `--fork` with `--resume`/`--continue` use the invocation workspace. See [extensions.md](extensions.md). |
| `pending namespace ... is connecting; retry after extension tools register` | A `pending_namespace` registry row is still present while an extension's tools register. Rows require an installed, enabled, trusted API v3+ extension declaring `registry`; rows shadowed by real tools or `mcp__<ns>__`/`mcp.<ns>__`/extension namespaces are filtered. Retry after registration settles; if the row is stale, inspect/reinstall the extension (the owning extension unregisters it on success or failure). |
| `bootstrap: SHA-256 verification failed` | The downloaded archive does not match `release.lock`; check the URL/network/proxy or republish the pinned archive. Do not edit the digest to bypass verification. |
| `bootstrap: refusing non-HTTPS/non-loopback URL` | Only HTTPS or exact loopback HTTP (`127.0.0.1`, `localhost`, `[::1]`) is accepted; use the pinned release URL or a local loopback test server. |
| `bootstrap: release archive contains ...` | The archive failed member safety checks (absolute/parent traversal/symlink/special file) or is missing required entries; reject it and regenerate with `bench/release_bundle.sh`. |
| `blood test --release` refuses tape/VM tests | Expected: Blood 0.0.28 release mode is native-only. Use `--skip-tag vm` (the gate does); run `@tag("vm")` tests in debug, seed, and fuzz lanes. |
| `blood profile --lines` unavailable | Host has no `perf` and SIGPROF line sampling is unsupported; use `--alloc`, `--heap-live`, and `--asm` (P5.7 M-5). |
| `fuzz` produced a `bt1_…` token | Re-run `blood test --replay '<token>'` on the same source; do not delete the failing case. |
| `blood test` reports `VM byte cap spent (67108864)` | Blood `0.0.28` caps interpreted VM execution per test; reduce per-seed VM work or run pure VM candidates with `--seed`/native lanes where applicable. |
| `bench/search_ab.py` says `identical-binaries` or missing baseline | Supply `HARNESS_SEARCH_BASELINE_DIR` containing `harness`, `harness-native`, `harness-manager` built from an earlier commit (not copies of current binaries); see [benchmarking.md](benchmarking.md). |
| `bench/compare_agents.py` says `agent reference manifest not found` | Provide a host-local manifest via `HARNES_AGENT_REFS_JSON`, `$HARNES_REF_ROOT/agents.json`, or `bench/agents.json` using opaque labels (`reference-a`, …), paths, versions, and optional `tui_args`/`env`; reference labels and paths are never committed. Run `python3 tests/agent_benchmark_smoke.py` for a self-contained synthetic check. |
| `catalog/SHA256SUMS` mismatch or `cmp` failure | Curated catalog artifacts were rebuilt/changed; restore exact pinned binaries/manifests (`harness-echo`, `harness-web-search`) or update hashes only through a reviewed integer/pin change. |
| CI fails at pinned Blood archive/checksum | Check `BLOOD_VERSION`/archive URL/SHA256SUMS from the official release; do not bypass checksum verification. |

If a diagnostic is not covered here, capture the exact command, exit code, stderr (with secrets removed), `harness doctor --json`/`status --json`, commit hash, and relevant gate log under `evidence/` before changing state.
