# Packages

HarneSSS manages immutable packages through `harness package`. Packages bundle
extensions, skills, prompts, themes, and provider/model data from local paths,
local git refs or commits, and verified local catalogs. Installs are hash-pinned,
transactional, and fail closed on symlinks, symlink parents, unsafe modes,
unknown or duplicate JSON keys, and embedded credentials.

Component-specific commands remain available:

- extensions/plugins: `harness extension install|update|remove|enable|disable|list`
- first-party content records (skills, prompts, themes): `harness content
  install|list|enable|disable|select|deselect|remove|resolve|trust`
- profiles/tool backends and official plugin pins: `harness install` with
  `--profile`, `--set`, `--feature`, `--tool`, `--plugin`, `--catalog`

Top-level `harness install`, `harness remove`, `harness uninstall`, `harness
list`, `harness update`, and `harness config` keep their existing installer and
extension-alias meanings: `harness install SOURCE ...` routes source arguments
to package install while installer flags remain the composition wizard;
`harness remove`/`uninstall` remove matching installed packages before falling
back to extension removal; `harness list --packages` and `harness config
--inspect` expose package state; and `harness update --extensions`, `--catalog
PATH`, and `--all` reconcile installed package pins. Explicit package operations
remain available as `harness package ...` with identical output and exit codes.

## Commands

```sh
harness package install PATH_OR_DIR_OR_MANIFEST [--json]
harness package install PATH [--project WORKSPACE --trust-project] [--json]
harness package install PATH [--manifest-sha256 HEX --tree-sha256 HEX] [--json]
harness package install --catalog CATALOG_PATH ID[@VERSION] [--json]
harness package remove ID [--json]
harness package uninstall ID [--json]
harness package list [--json]
harness package update ID SOURCE [--json] [--project WORKSPACE --trust-project]
harness package update ID --catalog CATALOG_PATH [--version VERSION] [--json]
harness package config ID [KEY=VALUE ...] [--json] [--reset] [--schema]
```

- `install` accepts a package directory containing `harness-package.json`, a
  path to a manifest JSON file, `git+file:///ABS/REPO@REF` (branch, tag, or
  full 40-hex commit), or `--catalog PATH ID[@VERSION]` (add `--version
  VERSION` to disambiguate a catalog with multiple versions of the same id).
- `update ID SOURCE` replaces the installed package only after the new source
  is fully verified; identical pins are a no-op and preserve the lock inode.
- `remove` and `uninstall` are aliases. They remove the package payload, owned
  extensions, package config, and lock row.
- `list` prints installed rows; `--json` emits the validated package lock.
- `config` reads or writes the package’s strict config schema in a private
  file, `--schema` prints its fields, and `--reset` removes stored values.

`--json` is line-oriented single-document JSON on stdout. Mutations print the
full package lock on success.

## Package manifest

`harness-package.json` is one strict JSON object. Unknown duplicate keys fail
closed. Lifecycle scripts and similar fields are rejected because unknown keys
are refused; no package artifact is ever executed during install.

```json
{
  "format_version": 1,
  "id": "acme.toolkit",
  "version": "1.2.0",
  "api_version": 1,
  "description": "Acme toolkit package",
  "dependencies": [
    { "id": "acme.base", "version": "1.0.0", "tree_sha256": "<64-hex>" }
  ],
  "extensions": [
    {
      "id": "acme-echo",
      "version": "1.0.0",
      "manifest": "extensions/echo/manifest.json",
      "manifest_sha256": "<64-hex>",
      "artifact": "extensions/echo/bin/harness-echo",
      "sha256": "<64-hex>",
      "project": false
    }
  ],
  "resources": [
    {
      "kind": "skill",
      "id": "review",
      "files": [
        { "source": "skills/review/SKILL.md", "target": "skills/review/SKILL.md", "sha256": "<64-hex>" },
        { "source": "skills/review/references/checklist.md", "target": "skills/review/references/checklist.md", "sha256": "<64-hex>" }
      ]
    },
    {
      "kind": "prompt",
      "id": "review-note",
      "files": [
        { "source": "prompts/review-note.md", "target": "prompts/review-note.md", "sha256": "<64-hex>" }
      ]
    },
    {
      "kind": "theme",
      "id": "acme-theme",
      "files": [
        { "source": "themes/acme-theme.json", "target": "themes/acme-theme.json", "sha256": "<64-hex>" }
      ]
    },
    {
      "kind": "provider",
      "id": "acme",
      "files": [
        { "source": "providers/acme.json", "target": "providers/acme.json", "sha256": "<64-hex>" }
      ]
    },
    {
      "kind": "model",
      "id": "acme-models",
      "files": [
        { "source": "models/acme.json", "target": "models/acme.json", "sha256": "<64-hex>" }
      ]
    }
  ],
  "config_schema": {
    "type": "object",
    "properties": {
      "base_url": { "type": "string", "minLength": 1, "maxLength": 128 },
      "timeout_ms": { "type": "integer", "minimum": 1, "maximum": 60000 },
      "mode": { "type": "string", "enum": ["a", "b"] },
      "enabled": { "type": "boolean" }
    },
    "required": ["base_url"],
    "additionalProperties": false
  }
}
```

Field rules:

- `id` and `version` use lowercase letters, digits, `.`, `_`, and `-` and
  reject `.`/`..`.
- `format_version` and `api_version` are `1`.
- `dependencies` pin an exact installed package `id`, `version`, and
  `tree_sha256`. The dependency must already be installed with those exact
  pins; updates and removals fail closed while dependents require the old pin.
- Extension pins verify exact manifest and artifact SHA-256 digests, then reuse
  the extension installer and extension lock. Extension manifests must match
  the declared id, version, and artifact digest.
- Resource `kind` is one of `skill`, `prompt`, `theme`, `provider`, `model`.
  Resource targets must stay in the kind’s directory:
  `skills/<id>/...` (including `skills/<id>/SKILL.md`),
  `prompts/<id>.md`, `themes/<id>.json`, `providers/<id>.json`, or
  `models/<id>.json`.
- All declared source and target paths are relative, normalized, and bounded.
  Every declared file is read once as a no-follow bounded regular-file snapshot
  and verified against its SHA-256 before install. Source files must be
  regular, non-symlink files with no group/other write or special mode bits.
- Skills validate required `SKILL.md` frontmatter and name/id equality; prompt
  files validate prompt frontmatter; themes validate through the same strict
  theme decoder used by the TUI; provider/model data must be one strict JSON
  object with only `providers` and `models` top-level keys and no embedded
  credential keys.
- `config_schema` is optional. When present it uses the strict object schema
  subset (`type: object`, `properties`, `required`,
  `additionalProperties: false`; property types `string`, `integer`, `boolean`
  with `enum`, `minimum`, `maximum`, `minLength`, `maxLength`, `description`).
  Embedded defaults or credential-like fields are rejected.

## Sources and pinning

- **Local paths:** a directory with `harness-package.json` or a manifest JSON
  file. The source path and manifest parent are walked without following
  symlinks. Optional `--manifest-sha256` and `--tree-sha256` verify the same
  pins recorded in the lock.
- **Git:** `git+file:///ABS/REPO@REF` or `@40-hex-commit`. The manager resolves
  the ref to a full commit with a fixed `/usr/bin/git` environment, walks the
  repository tree with `ls-tree -z`, rejects symlinks, submodules, and unsafe
  paths, and reads blobs with `cat-file blob` so working-tree filters and hooks
  are never involved. The resolved commit is recorded in the lock. Network git
  URLs are default-denied.
- **Verified catalogs:** a local strict JSON file pinned by SHA-256:

```json
{
  "format_version": 1,
  "packages": [
    {
      "id": "acme.toolkit",
      "version": "1.2.0",
      "source": "packages/acme-toolkit",
      "manifest_sha256": "<64-hex>",
      "tree_sha256": "<64-hex>"
    }
  ]
}
```

  `source` is a relative local path, an absolute local path, or
  `git+file://...`; network sources are rejected. `manifest_sha256` pins the
  exact manifest bytes and `tree_sha256` pins the canonical manifest/tree
  digest computed from the verified extension, dependency, and resource pins.
  Catalog and package lock rows record both pins. Network catalog locations are
  default-denied.

## Package store and scope

- User packages materialize at
  `$XDG_CONFIG_HOME/harness/packages/<id>/` and config at
  `$XDG_CONFIG_HOME/harness/package-config/<id>.json`.
- Project packages (`--project WORKSPACE --trust-project`) materialize at
  `<workspace>/.harness/packages/<id>/` and grant the exact normalized workspace
  in `$XDG_CONFIG_HOME/harness/trust.json` so runtime package content is
  trusted. Project installs without `--trust-project` are refused. One package
  id cannot span scopes simultaneously.
- `$XDG_CONFIG_HOME/harness/packages/lock.json` and `guard.lock` are private
  (`0600`) beneath `0700` directories. `lock.json` is atomically replaced with a
  staged durable write; `guard.lock` is a stable flock inode. Existing lock,
  guard, payload, manifest copy, and config files must be regular non-symlink
  files with their exact expected modes; symlink or unsafe state fails closed.
- Package payloads are immutable while installed. Identical reinstall checks
  the installed manifest copy and all resource hashes and returns the existing
  lock unchanged. Replacing content requires `update`.
- Staging uses `<packages-parent>/package-staging` (or
  `<workspace>/.harness/package-staging`), never visible to package scanners.
  Updates swap the payload directory through a backup, install/update extension
  locks, grant project trust, then commit the package lock. Any failure restores
  the prior payload, extension lock entries, and trust state; incomplete
  rollback is reported explicitly rather than claimed as success.
- Bundled skills, prompts, and themes are installed in the existing package
  discovery layout (`skills/<id>/SKILL.md` with references/assets,
  `prompts/<id>.md`, `themes/<id>.json`), so lazy skills, prompt commands, and
  theme discovery read them without a second convention.
- Provider/model data is validated and installed under `providers/` and
  `models/` inside the package directory with `package list` and `package
  config` metadata. Merging package provider/model rows into the runtime model
  catalog remains a separate integration boundary.

## Security boundaries

- No lifecycle scripts run at any point; manifests with script fields fail as
  unknown keys.
- Checksums are exact SHA-256 pins, not signatures. The package manager relies
  on the fixed external `/usr/bin/sha256sum` helper and never trusts a small
  pre-alpha crypto implementation for package verification.
- Reads fail closed on symlink components, changed file identity during read,
  oversized inputs, duplicate keys, unknown keys, invalid UTF-8/frontmatter,
  and embedded credentials in provider/model data or config schemas.
- All package state stays out of startup hot paths; the `harness` launcher only
  routes `package` commands to `harness-manager`.
