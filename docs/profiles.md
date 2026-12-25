# Installer profiles

`harness install` computes a plan, shows issues/notes, and applies it transactionally only with `--yes` (interactive runs show the plan and prompt `apply this plan? [y/N]`; EOF/decline/failure never applies). `--dry-run` never writes state. Re-running an identical plan is idempotent and preserves lock/entry inodes where applicable. `bootstrap.sh` runs the same installer from the pinned release archive and forwards these flags unchanged.

```sh
harness install --dry-run --json --profile recommended
harness install --yes --json --profile recommended
harness install --profile custom --set search=ripgrep --set json=native --plugin echo@1.0.0 --yes
harness install --profile custom --plugin web-search@1.0.0 --set web-search=curl --yes
```

Flags: `--dry-run`, `--json`, `--yes`, `--profile minimal|recommended|blood-only|classic|custom`, `--set CAPABILITY=BACKEND` (repeatable), `--plugin ID@VERSION` (repeatable), `--catalog PATH`, `--trust-project`.

## Profiles

| Profile | Default backends | Notes |
|---|---|---|
| `minimal` | native core only; web-search `off` | Rejects tool backends (`--set search=ripgrep` → profile-denied) and optional plugins (`--plugin ...` → profile-denied). No optional capability plugins. |
| `recommended` | `search=ripgrep`; `find/json/pick/diff=native`; `web-search=off` | Uses the measured end-to-end Linux x86-64 default; ripgrep must be present/version-compatible. |
| `blood-only` | native backends wherever available; `web-search=off` | External tool fallbacks are explicit and reported honestly; no parity claim beyond measured native paths. |
| `classic` | `search=ripgrep`, `find=fd`, `json=jq`, `pick=fzf`, `diff=git`, `web-search=off` | Requires the classic tools; no silent fallback. |
| `custom` | native defaults; each capability independently overridable with `--set` | Plugins are installed only when explicitly pinned with `--plugin ID@VERSION`. Web search requires explicit `web-search=curl`, a validated loopback/HTTPS base URL, and a 0600 auth file (see [configuration.md](configuration.md)). |

**Web search defaults off in every profile.** It can only be selected under `custom` with `web-search=curl` and trusted runtime configuration; `recommended`/`classic`/`minimal`/`blood-only` never enable it. `web-search` requires an explicit approval (`--yes`) at call time plus a locked, enabled, trusted plugin declaring the `web-search` capability.

## Plan fields and validation

`--json` emits `profile`, `ok`, `items` (`capability`, `backend`, `kind` native/tool/none, `tool`, `required_version`, `detected_version`, `present`, `status`), `plugins` (`id`, `version`, `sha256`, `manifest_sha256`, `project`, `status`, paths), `notes`, and `issues`. `ok:false`/issues produce a non-zero exit and no apply.

- Plan validation checks capability/backend names, tool detections/versions, plugin pins against the local catalog or `--catalog PATH`, exact-byte SHA-256 of manifests and artifacts through external `/usr/bin/sha256sum`, immutable installed versions, and dependency pins.
- Network/URL locations in catalog manifests/artifacts are denied (`network-denied`); catalog manifests and artifacts must be local verified paths. The only network download path is `bootstrap.sh`, which fetches the SHA-256-pinned release archive named by `release.lock` over HTTPS or exact loopback HTTP.
- Installed plugin versions are immutable. `harness install --plugin ID@VERSION` rejects changing an installed ID to a different version (`update-rejected`) and preserves state; use the explicit extension update operation (`harness extension update MANIFEST ENTRY`) or remove and reinstall the pinned version.
- Project plugins require explicit `--trust-project` in addition to being selected; project content similarly requires `--project WORKSPACE --trust-project` for `harness content install`.
- Apply snapshots the verified bytes, installs through the extension lock, and writes `$XDG_CONFIG_HOME/harness/installer/config.json` (mode 0600). Rollback removes newly installed plugins if a later step fails; rollback is not claimed safe against concurrent writers and reports incomplete rollback rather than claiming success.
- `--catalog PATH` is a trusted admin-provided local catalog (with `SHA256SUMS`/pins); its pins are self-referential to that catalog, not a publisher signature.

## Doctor and status

`harness doctor --json` is read-only and reports `ok`, `config_present`, `profile`, `issues`, `notes`, detected `tools`, and `extension_issues`. `harness status --json` returns the versioned (`status_version:1`) requested selections/plugin pins alongside actual locked extensions, enabled/trusted state, capabilities, and permissions; invalid config/lock fails closed with no stdout and a diagnostic on stderr.

## Catalog

The built-in catalog contains `echo@1.0.0` and `web-search@1.0.0` Linux x86-64 ELF artifacts with `catalog/SHA256SUMS`. Inspect with `harness catalog --json` (or `--catalog PATH`). Official plugins are not auto-selected by any profile; pin them explicitly with `--plugin`. The clean-room proof exercises every profile in an isolated fresh environment and an extension update plus failed-update rollback against the released `echo` plugin.
