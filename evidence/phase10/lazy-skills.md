# Lazy Agent Skills discovery and invocation

Scope: `content.lazy-skills` in `docs/parity.json`.

## Contract

- Discovery roots, first valid ID wins:
  1. `<workspace>/.agents/skills/<name>/SKILL.md`
  2. `<workspace>/.harness/skills/<name>/SKILL.md`
  3. `<workspace>/.harness/packages/<pkg>/skills/<name>/SKILL.md`
  4. `$HOME/.agents/skills/<name>/SKILL.md`
  5. `<config home>/harness/skills/<name>/SKILL.md`
  6. `<config home>/harness/packages/<pkg>/skills/<name>/SKILL.md`
- Workspace scopes (1–3) require an exact workspace trust grant. Untrusted
  project skills are omitted from prompt metadata, completion, and runtime
  lookup; an untrusted project skill with a user skill's ID shadows and denies
  fetch rather than falling through.
- The startup/provider snapshot carries one kind-7 `SkillIndex` instruction
  block containing only bounded metadata lines:
  `- name: "<id>" | description: "<sanitized>" | path: "<SKILL.md>"`.
  The fixed header marks this metadata as untrusted data, not instructions.
  Full instructions are never injected at startup; selected content-store
  skill records retain their existing kind-1 behavior.
- Full instructions load on demand through model reads of the advertised
  `SKILL.md` path or `/skill:<name> [ARGS...]`. Slash invocation fetches the
  verified body through the fixed manager operation
  `content runtime --workspace W --skill ID --frames`, strips frontmatter,
  and reuses prompt placeholder expansion and secret-redaction bounds.
- Frontmatter: required `name` (must match the directory and pass the content
  ID rule) and `description` (≤1024 bytes, control/line-separator/bidi text
  rejected, block scalars folded). Optional `argument-hint` (≤256 bytes) and
  strict `disable-model-invocation` / `user-invocable` booleans.
  `disable-model-invocation: true` hides a skill from model metadata while
  keeping `/skill:` working; `user-invocable: false` keeps it in model
  metadata while denying `/skill:` and completion.
- Bundled `references/` and `assets/` directories remain beside the advertised
  `SKILL.md`; discovery does not reject or modify them.
- Symlinked skill directories or `SKILL.md` files are skipped and resolve as
  unknown; malformed frontmatter is omitted from discovery and fails closed
  when explicitly fetched. Completion rows are exposed as `skill:<name>` with
  the frontmatter `description` and `argument-hint`.

## Fixtures and verification

- Fixtures: `evidence/phase10/skills/{review,hidden,model-only,inject}/SKILL.md`.
- `python3 tests/skills_integration.py ./harness` — **63 checks**, covering
  untrusted/trusted project + workspace-package + user + user-package scopes,
  project-over-user override, untrusted shadow denial, metadata-only prompt
  blocks with no body markers, `references/`/`assets/` preservation,
  completion rows, `/skill:` expansion and placeholder arguments, unknown and
  invalid IDs staying literal, invocation controls, malformed/control/bidi/
  symlink rejection, block-scalar prompt-injection folding, and body-only
  loading.
- `blood test app/prompt_tests.blood app/content_client_tests.blood manager/content_tests.blood`
  covers parser and frame/decode boundaries (including duplicate kind-7
  rejection and runtime argv shape).
