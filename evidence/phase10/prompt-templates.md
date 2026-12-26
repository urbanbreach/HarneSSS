# Prompt template expansion and frontmatter evidence

Scope: `content.prompt-templates` expansion/frontmatter, content-store
metadata listing, `/name` completion, user/project/package Markdown prompt file
discovery (with trust and precedence), explicit `/prompt FILE [ARGS...]`
expansion, and extension-command precedence. The row is complete.

## Implemented

- **Argument slicing:** `${@:N}` selects arguments from 1-based position `N`
  (1..16, canonical decimal); `${@:N:L}` selects at most `L` arguments
  (0..16, canonical decimal). Out-of-range start/count yields an empty slice;
  whitespace-joined arguments use one ASCII space. Slice output is bounded by
  the existing output cap and the 64-candidate pre-scan count.
- **Malformed slice forms fail closed:** `${@:0}`, `${@:17}`, `${@:01}`,
  `${@:2x}`, `${@:2:}`, `${@:2:x}`, `${@:2:17}`, `${@:2:01}`, `${@:2:1x}`,
  and unclosed `${@:2:1` are fixed expansion errors. Uncommitted text such as
  `${@:}`, `${@:x}`, and `${ARGUMENTS:1}` stays literal.
- **Markdown frontmatter:** `parse_prompt_template` parses leading `---`
  frontmatter with `description` and `argument-hint`, strips it before
  placeholder scanning, and returns metadata for future completion wiring.
  - Unknown keys and nested indented YAML are ignored.
  - Single-line quoted values, folded (`>`, `>-`, `>+`) and literal (`|`,
    `|-`, `|+`) block scalars are supported; CRLF line endings are accepted.
  - Malformed/unclosed frontmatter, duplicate known keys, unterminated quoted
    values, stray indented lines, and unknown bare lines fail closed.
  - Bounds: frontmatter 16 KiB, description 4096 bytes, argument-hint 256
    bytes.
  - Placeholders inside frontmatter are never expanded.

## Verification

```sh
blood check app --all-errors
blood test app/prompt_tests.blood --timeout 30
```

Result: **22/22** prompt tests pass, including the new slicing, literal
fallback, frontmatter parsing, block scalar, CRLF, and malformed-frontmatter
cases. Existing quoting, default, secret-redaction, candidate-count, output
bound, and slash-command tests remain green.

## Content-store prompt completion

- Additive manager route `content commands --workspace W --rows` verifies every
  selected, enabled, trusted, in-scope prompt body (including SHA-256), parses
  frontmatter, and emits one JSON object per line:
  `{"id":..,"description":..,"argument_hint":..}`. Frontmatter description
  overrides manifest description; malformed frontmatter fails the command
  closed; deselected/out-of-scope rows are omitted; empty state stays read-only.
- Runtime decoder is strict: UTF-8, final LF, no CR/empty lines, exact fields
  (unknown fields rejected), valid prompt IDs, unique IDs, 4096-byte
  description, 256-byte argument-hint, 256 rows, 256 KiB total.
- TUI `refresh_resources` loads the metadata after startup and `/reload`;
  slash completion lists `/name` with `argument-hint — description` (or the
  plain description), skips reserved built-in collisions, and deduplicates.
- Verification: `blood test app/content_client_tests.blood` (13 passed),
  `blood test app/ui/run_tests.blood` (38 passed), and
  `tests/content_runtime_integration.py` extended to **223 checks** covering
  frontmatter metadata, manifest fallback, deselection, and malformed
  frontmatter refusal through the real manager.

## Extension-command precedence

`extension.commands` is now implemented. Shared new-input expansion invokes an
enabled extension command first and falls back to prompt templates only when the
manager reports the command unknown; disabled extensions therefore reveal a
colliding prompt template again. TUI completion lists extension commands before
prompt templates so `/name` and argument completions resolve the same winner.
Verified by `app/ui/run_tests.blood`, `app/new_input.blood` coverage, and
`tests/extension_commands_integration.py` (11 checks including disabled fallback
and re-enabled precedence).

Package prompt files use the documented `<packages root>/<pkg>/prompts/`
convention, so installed package resources are discovered without a second
registry; `/reload` refreshes completion metadata.


## Prompt file discovery (added)

Manager content resolution now discovers Markdown prompt files from:

- `<workspace>/.harness/prompts/<name>.md` (requires exact workspace trust)
- `<config home>/harness/prompts/<name>.md`
- `<workspace>/.harness/packages/<pkg>/prompts/<name>.md` (requires trust)
- `<config home>/harness/packages/<pkg>/prompts/<name>.md`

Precedence is workspace direct > user direct > selected content-store prompt >
workspace package > user package, first ID wins. Workspace trust is required
whenever workspace prompt files exist; malformed frontmatter, unsafe files,
and oversized metadata fail closed in both `content commands --rows` (TUI
`/name` completion) and `content runtime --prompt ID` (expansion before agent
intake). Covered by `tests/content_runtime_integration.py` and fixtures under
`evidence/phase10/prompt-files/` and `tests/content_runtime_integration.py`
(260 checks), including `/prompt-file` / `/prompt` explicit-path expansion,
missing/malformed/symlink refusal, and secret redaction.
