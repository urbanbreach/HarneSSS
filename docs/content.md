# Skills, prompts, context, and themes

Content is managed as immutable, hash-verified records in the content store via
`harness content`. Records can be kind Skill, Prompt, Theme, or Workspace
context, with user/project/package origins, enable/deselect state, and explicit
trust for project origins. Selected records resolve to bounded instruction
frames with untrusted-data labeling where applicable; resolution is fail-closed
and respects workspace trust.

- **Extension commands:** enabled API v2 extension commands take precedence
  over prompt templates with the same ID; disabling the extension restores
  template expansion. Extension command metadata and argument completion come
  from manifests, and invocation uses the framed `commands` call capability.
- **Prompt templates:** prompt argument expansion supports positional, default,
  and `${@:N}`/`${@:N:L}` slice substitutions, shell-like quoting, leading
  Markdown frontmatter (`description`, `argument-hint`) parsed and stripped
  before expansion, and secret redaction before intake; command shape
  `/<name> args` is expanded through the shared new-input path. Selected prompt
  rows and Markdown prompt files expose verified metadata through `content
  commands --rows`, and TUI inline completion lists them as `/name` commands
  with argument-hint and description while reserved built-ins still win
  collisions.
- **Prompt files:** Markdown prompts are discovered from
  `<workspace>/.harness/prompts/`, `<config home>/harness/prompts/`,
  `<workspace>/.harness/packages/<pkg>/prompts/`, and
  `<config home>/harness/packages/<pkg>/prompts/` (`<name>.md`). Workspace
  prompt files require an exact workspace trust grant. Precedence is workspace
  direct files > user direct files > selected content-store prompts > workspace
  package files > user package files, first ID wins. Malformed frontmatter,
  unsafe files, and oversized metadata fail closed for both command listing and
  expansion. Explicit template files expand with `/prompt FILE [ARGS...]`
  (alias `/prompt-file FILE [ARGS...]`); relative paths resolve against the
  workspace, final symlinks/non-files/missing files fail closed, and shell-like
  argument quoting/shape bounds match content prompt expansion. Repeatable
  `--prompt-template PATH` flags add validated Markdown prompt files
  (command ID from the filename stem) to listing and expansion for ask, TUI,
  RPC, and ACP; they load even when `--no-prompt-templates` disables discovery
  and never write to the content store. Invalid, unreadable, symlinked,
  malformed, or oversized explicit paths fail closed.
- **Context:** context files are loaded from the agent directory, the
  working directory, and its parent directories (root-to-leaf); a file applies
  when running in its directory or any descendant. Each directory selects the
  first present candidate in precedence order (`AGENTS.override.md`,
  `AGENTS.md`, `AGENTS.MD`, `CLAUDE.md`, `CLAUDE.MD`); child directories are
  not scanned. Workspace context files require an exact workspace trust grant
  and are injected with an untrusted-data label.
  `SYSTEM.md` / `APPEND_SYSTEM.md` load from `<config home>/harness/` (user)
  and `<workspace>/.harness/` (project); a present project file requires an
  exact workspace trust grant and overrides the corresponding user file rather
  than combining with it. System instruction blocks shape the single base
  system message (replace or append), are omitted from appended provider
  blocks, and are re-resolved with TUI per-turn preparation so removal/trust
  revocation reverts the base prompt. `ask`, `resume`, `tui`, `rpc`, `json-v2`,
  and `acp` accept `--system-prompt TEXT` (replace), `--append-system-prompt
  TEXT` (append after file/instruction appends), and `--no-context-files`
  (skip AGENTS discovery/trust while still resolving SYSTEM/APPEND and selected
  content-store instructions).
- **Themes:** built-in `dark`, `light`, and `system`, plus user
  (`<config home>/harness/themes`), workspace
  (`<workspace>/.harness/themes`), and package
  (`<workspace>/.harness/packages/<pkg>/themes` and
  `<config home>/harness/packages/<pkg>/themes`) JSON themes validated strictly
  (semantic roles, vars, oklch/hex/palette), fail closed on invalid documents,
  reload via TUI `/reload`, and feed both TUI palettes and HTML session export.
  Direct workspace/user themes override package themes; workspace package
  themes override user package themes; package directories are visited in
  sorted order and an invalid first match fails closed. The `theme` setting
  accepts a theme name or an arbitrary `<light>/<dark>` pair of valid theme
  names (including `light/dark`), resolving from terminal background luminance
  (RGB reports first, `COLORFGBG` fallback). The `system` palette selects the
  built-in light or dark palette from terminal background luminance (with a
  dark fallback), and custom themes without an explicit `appearance` infer
  light or dark from their surface/text colors. Terminal background changes
  re-resolve `system` and pair themes live; repeated identical reports do not
  repaint.
- **Skills:** Agent Skills are discovered lazily from
  `<workspace>/.agents/skills/<name>/SKILL.md`,
  `<workspace>/.harness/skills/<name>/SKILL.md`,
  `<workspace>/.harness/packages/<pkg>/skills/<name>/SKILL.md`,
  `$HOME/.agents/skills/<name>/SKILL.md`,
  `<config home>/harness/skills/<name>/SKILL.md`, and
  `<config home>/harness/packages/<pkg>/skills/<name>/SKILL.md`. Ancestor
  `.agents/skills` directories are also discovered from the workspace parents
  up to (but not past) the repository root or `$HOME`, and standalone
  `<name>.md` skill files directly inside any skill root are supported in
  addition to `<name>/SKILL.md` directories. Only metadata (name, description,
  path) is advertised to the model in a bounded kind-7 index block; full
  instructions load on demand through model file reads or
  `/skill:<name> [ARGS...]` (which strips frontmatter and expands prompt
  placeholders). Required frontmatter is `name` (matching the directory) and
  `description`; optional `argument-hint` and `disable-model-invocation` /
  `user-invocable` booleans control completion and invocation. Optional
  `license`, `compatibility`, `metadata` (a bounded `key: value` mapping), and
  `allowed-tools` (parsed for discovery, never enforced as a permission) are
  accepted; unknown keys and their nested scalar blocks are ignored. Directory
  `SKILL.md` files require valid required metadata; standalone `.md` files are
  parsed leniently, falling back to the file stem for a missing/invalid name
  and tolerating missing/invalid optional fields with recorded warnings.
  Workspace-scoped skills require an exact workspace trust grant and untrusted
  project skills shadow/fail closed rather than falling through to user
  skills; symlinked files/directories and malformed or control/bidi-bearing
  required metadata are rejected. Bundled `references/` and `assets/`
  directories remain available beside the advertised SKILL.md path.
  `/skill:<name>` command rows are gated by the `enableSkillCommands`
  setting (compatible alias `enable_skill_commands`, default true); when false
  skill commands are omitted from prompt command listing while skill discovery
  and lazy loading remain available.
  Installed content-store skill records continue to resolve as selected
  kind-1 instruction blocks. Repeatable `--skill PATH` flags accept a skill
  directory containing `SKILL.md` or a `SKILL.md` file directly; validated
  frontmatter supplies the command ID, description, argument hint, and
  invocation controls. Explicit skills are advertised in the kind-7 index,
  listed in commands, and fetched lazily by `/skill:<name>` even when
  `--no-skills` disables discovery, without mutating the content store.
  Invalid, unreadable, symlinked, malformed, or oversized explicit paths fail
  closed.

## Current boundaries

Extension-command precedence and manifest-declared static commands are
implemented, and API v3 extensions can publish dynamic command metadata through
the `registry` callback; dynamic rows merge with static declarations under the
same deterministic precedence and completion path. Extension-command invocation
shares the extension permission gate (network-permission plugins require
explicit approval and are not auto-approved for slash commands), and project
content still requires workspace trust. Remaining platform-dependent work is
tracked in `docs/parity.md`.
