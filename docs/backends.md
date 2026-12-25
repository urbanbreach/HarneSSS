# Blood and classic backend choices

Every optional capability has a fixed backend set; the model can supply only documented tool arguments and never chooses a backend or executable. The installer records selections, the manager applies them to delegated CLI calls, and each backend has conformance fixtures plus benchmarks. There is no silent fallback to a different backend.

| Capability | Backends | Requirements / behavior |
|---|---|---|
| `search` | `native`, `ripgrep`, `off` | Native uses the in-process search engine; `ripgrep` delegates to an exact-version-detected `rg` (≥ 14.0.0) with canonical output validation; `off` denies with the disabled/exit-3 error. `recommended` selects `ripgrep`; `blood-only`/`minimal` select `native`. |
| `find` | `native`, `fd`, `off` | Native descriptor walker; `fd` delegates to `fd` (≥ 10.5.2) plus GNU `/usr/bin/stat` (≥ 9.12) with option injection prevented; canonical sorted output. `recommended`/`native` profiles use native. |
| `json` | `native`, `jq`, `off` | Native conversion/filtering; `jq` adapter receives the exact validated snapshot on stdin. Output equality and JSON sweep conformance are checked. |
| `pick` | `native`, `fzf`, `off` | Native in-process picker; `fzf` adapter receives the exact snapshot on stdin and validates canonical shape. |
| `diff` | `native`, `git`, `off` | Native structured diff; `git` adapter delegates with validated argv and deadline. |
| `web-search` | `off`, `curl` | `off` everywhere by default. `curl` is selectable only in `custom`, requires a trusted HTTPS or loopback-HTTP base URL and a 0600 auth file, explicit capability approval, and a locked `web-search` plugin. |

## Selection and switching

Selections live in `$XDG_CONFIG_HOME/harness/installer/config.json` (`format_version`, `profile`, `selections`, `plugins`, mode 0600). Switch backends with:

```sh
harness install --profile custom --set search=native --set json=jq --yes
harness doctor --json
harness status --json
```

The core does not hard-code backend code paths for optional capabilities: with an installer config present, delegated CLI calls go through `harness-manager` (with recursion-marker protection), which applies the recorded default when `--backend` is omitted. Explicit `--backend` values must match the capability's allowed set and still pass the permission/approval path. With no installer config, direct CLI calls use native defaults; missing/invalid config disables optional capabilities fail-closed.

The optional-tool plugin schemas are advertised only when configuration and locked plugins validate (the agent's capability list is built from that state); disabled or malformed model calls become ordered `ERROR invalid or disabled tool call` results rather than executing anything.

## Measured defaults and comparison

`recommended` uses `search=ripgrep` and native `find/json/pick/diff`; this is the measured end-to-end Linux x86-64 default (see `bench/README.md` and `evidence/phase6/scorecard/` for absolute native/classic measurements). Search A/B gates compare current binaries to a supplied earlier baseline with a 1.05 median-ratio budget and identical output verification; classic/native conformance and modular tests cover both directions. Backend benchmarks are informational where the gate scope says so; no blanket “fastest” claim is made.

## Plugin-backed capabilities

Official plugins are separate binaries (`harness-echo`, `harness-web-search`) built from Blood packages in `plugin/`. The `echo` plugin provides `echo`; `web-search` provides `web-search` and performs network-capable curl calls only after runtime approval and environment/capability-token checks. See [plugin-authoring.md](plugin-authoring.md) and [permissions.md](permissions.md).
