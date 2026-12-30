# Packages

HarneSSS manages immutable packages through `harness package`. Packages bundle
extensions, skills, prompts, themes, and provider/model data from local paths,
local and remote git refs or commits, npm registry packages, reference package
manifests, and verified local catalogs. Installs are hash-pinned, transactional,
and fail closed on symlinks, symlink parents, unsafe modes, unknown or duplicate
JSON keys, embedded credentials, traversals, and oversized inputs.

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
harness package install git+https://HOST/REPO[@REF] [--json]
harness package install git+ssh://git@HOST/REPO[@REF] [--json]
harness package install npm:PACKAGE[@VERSION_OR_TAG] [--json]
harness package install --catalog CATALOG_PATH ID[@VERSION] [--json]
harness package remove ID [--json]
harness package uninstall ID [--json]
harness package list [--json]
harness package update ID SOURCE [--json] [--project WORKSPACE --trust-project]
harness package update ID --catalog CATALOG_PATH [--version VERSION] [--json]
harness package config ID [KEY=VALUE ...] [--json] [--reset] [--schema]
```

- `install` accepts a package directory containing `harness-package.json`, a
  directory or file containing a reference package manifest (`package.json`
  with a neutral `harness` resources mapping, or conventional `skills/`,
  `prompts/`, `themes/`, and `extensions/*/manifest.json` directories), a path
  to a manifest JSON file, `git+file:///ABS/REPO@REF`,
  `git+https://HOST/REPO[@REF]`, `git+ssh://git@HOST/REPO[@REF]`,
  `git:https://...`, `git:http://...`, `git:ssh://...`, `git:file://...`,
  `git:HOST/REPO[@REF]` (shorthand for `git+https://`), a plain `https://...git`
  repository URL, `npm:PACKAGE[@VERSION_OR_TAG]`, or `--catalog PATH
  ID[@VERSION]` (add `--version VERSION` to disambiguate a catalog with
  multiple versions of the same id).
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
  "keywords": ["acme", "toolkit"],
  "preview": "Acme toolkit package preview",
  "changelog_path": "CHANGELOG.md",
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
  reject `.`/`..`. Optional `keywords` is a bounded list (<=32 strings, <=64
  clean bytes each), `preview` is bounded clean metadata text, and
  `changelog_path` is a bounded relative path (<=256 bytes, not
  `harness-package.json`) used by `harness changelog` package updates.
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

## Reference package manifest import

A package directory, git tree, or npm tarball without `harness-package.json`
may provide a reference package manifest as `package.json` with a neutral
`harness` resources mapping, or conventional package directories (`skills/`,
`prompts/`, `themes/`, and `extensions/<id>/manifest.json`). A conventional
directory package may omit the `harness` mapping entirely.

```json
{
  "name": "@acme/toolkit",
  "version": "1.2.0",
  "harness": {
    "skills": ["./resources/skills"],
    "prompts": ["./resources/prompts/*.md"],
    "themes": ["./resources/themes/*.json"]
  }
}
```

- Paths are relative to the package root; `*`, `?`, and `**` globs are
  supported. `!` and `-` entries exclude matches, `+` marks an include, and an
  explicit empty array (`[]`) disables discovery for that kind. Traversal,
  absolute paths, control characters, duplicate keys, and unmatched include
  patterns fail closed.
- Skill directories must contain `SKILL.md`; bundled files under the skill
  directory become `skills/<id>/...` resources. Conventional standalone
  `skills/<id>.md` files map to `skills/<id>/SKILL.md`. Prompts and themes map
  to `prompts/<id>.md` and `themes/<id>.json`.
- Extension entries under `extensions/<id>/manifest.json` are validated and
  hash-pinned like package extension pins; reference `extensions` patterns
  must target `extensions/` and fail closed if no valid extension manifest is
  selected. Other source paths cannot be imported because that would require
  executing or compiling code.
- The `harness` mapping also accepts `changelogPath` (default `CHANGELOG.md`),
  `keywords`, and `preview` metadata. `scripts`, dependency fields, and unknown
  keys are rejected.
- The package id is derived from the npm-style `name` (`@scope/name` becomes
  `scope.name`). The `version` uses the normal package version rules.
- Import computes exact SHA-256 pins for every imported file and writes the
  canonical `harness-package.json` manifest into the immutable package store.
  Nothing in the source package is executed.

## Sources and pinning

- **Local paths:** a directory with `harness-package.json`, a directory or JSON
  file with a reference package manifest, or a `package.json` path. The source
  path and manifest parent are walked without following symlinks. Optional
  `--manifest-sha256` and `--tree-sha256` verify the same pins recorded in the
  lock.
- **Git:** local `git+file:///ABS/REPO@REF`, remote
  `git+https://HOST/REPO[@REF]`, `git+ssh://git@HOST/REPO[@REF]`, and plain
  `https://...git` URLs (a ref defaults to `HEAD`). The `git:` shorthand also
  accepts `git:https://...`, `git:http://...`, `git:ssh://...`,
  `git:file://...`, and `git:HOST/REPO[@REF]` (normalized to `git+https://`).
  The manager resolves the
  ref to a full 40-hex commit with a fixed `/usr/bin/git` environment, walks
  the repository tree with `ls-tree -z`, rejects symlinks, submodules, unsafe
  paths, and duplicates, and reads blobs with `cat-file blob` so working-tree
  filters and hooks are never involved. Remote repos are fetched into a private
  temporary bare repository under `package-staging`; `git+http://` is accepted
  only for loopback hosts, embedded credentials are rejected, and `git+ssh://`
  requires the `git@` user with host-key checking enabled. The canonical origin
  URL (without the ref) and resolved commit are recorded in the lock.
- **npm registry:** `npm:PACKAGE[@VERSION_OR_TAG]` (including scoped names) uses
  `https://registry.npmjs.org` by default, or `HARNESS_PACKAGE_NPM_REGISTRY_URL`
  when set (HTTPS or loopback HTTP only, without credentials, query, or
  fragment). Registry metadata is fetched with fixed `/usr/bin/curl` flags
  (no config file, proxy, credentials, or redirects) and resolves the exact
  version or dist-tag (`latest` when omitted). The selected version must provide
  a `dist.integrity` entry using SHA-512 or SHA-256; the downloaded tarball is
  verified through the fixed external `/usr/bin/sha512sum` or
  `/usr/bin/sha256sum` before extraction. Gzip decompression and tar extraction
  are bounded, require every entry under `package/`, reject symlinks, links,
  special files, traversal, duplicates, and unsafe entries, and materialize
  regular files with private modes. `package.json` must match the resolved
  package name/version and must not declare lifecycle scripts. Both
  `harness-package.json` and the neutral reference manifest mapping are
  supported. The lock records `source_kind: "npm"`, the tarball URL as
  `source_origin`, and `source_integrity` as `sha512:<hex>` or `sha256:<hex>`.
  No npm lifecycle scripts or npm runtime dependencies are installed or run.
- **Lock source pins:** `source_kind` is `local`, `git`, `catalog`, or `npm`;
  `source_origin` records the local path, repository URL, or npm tarball URL;
  `git_commit` is the full pinned commit for git sources (empty otherwise); and
  `source_integrity` is the canonical SHA-512 or SHA-256 tarball digest for npm
  sources (empty otherwise).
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
  config` metadata. User package provider/model rows merge into the runtime
  model catalog (`harness models`); workspace-scoped project package
  provider/model discovery is not yet wired into the runtime model catalog and
  remains a separate integration boundary.

## Settings-declared packages, reconciliation, and changelogs

- Compatible settings (`settings.json`) may declare packages in `packages` and
  `extensions` arrays (up to 64 entries each); `package_declared_sources`
  merges them in order and deduplicates. Entries may be package sources,
  `catalog:id[@version]`, or `id[@version]` resolved through configured
  catalogs.
- `package_reconcile_declared(workspace, trust_project)` prepares each declared
  package, installs missing packages, updates changed pins, and returns
  `{installed, updated, warnings}`. `package_startup_warnings(workspace,
  trust_project)` reports unreadable locks, installed package validation
  failures, and declared packages that fail to load without mutating state.
- `package_pending_changelogs()` returns installed packages whose version is
  newer than `last_seen_version` with their bounded `changelog_path` content;
  `harness changelog [--json]` includes these entries (JSON `packages` array or
  text "Package changelog updates:" section) and marks them seen via
  `mark_package_changelogs_seen()`. Catalog-sourced packages can update through
  a configured catalog without repeating the source when the id resolves
  uniquely.

## Security boundaries

- No lifecycle scripts run at any point; manifests with script fields fail as
  unknown keys, and npm `package.json` script fields are rejected.
- Checksums are exact SHA-256 pins (plus npm registry SHA-512/SHA-256 tarball
  integrity), not signatures. The package manager relies on the fixed external
  `/usr/bin/sha256sum`, `/usr/bin/sha512sum`, `/usr/bin/git`, `/usr/bin/curl`,
  and `/usr/bin/tar` helpers and never trusts a small pre-alpha crypto
  implementation for package verification.
- Remote git and npm fetches are bounded, loopback-only for plaintext HTTP, and
  never permit embedded credentials. Verified local catalogs and catalog
  locations remain network-denied; remote catalogs are not fetched.
- Reads fail closed on symlink components, changed file identity during read,
  oversized inputs, duplicate keys, unknown keys, invalid UTF-8/frontmatter,
  symlink/hardlink/special archive entries, traversal, unmatched import
  patterns, and embedded credentials in provider/model data or config schemas.
- All package state stays out of startup hot paths; the `harness` launcher only
  routes `package` commands to `harness-manager`.
