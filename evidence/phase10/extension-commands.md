# Extension commands (API v2)

`extension.commands` implements manifest-declared slash commands for enabled,
trusted API v2 extensions.

## Contract

- Manifest fields: `api_version: 2`, `capabilities` containing `commands`, and
  bounded static `commands` descriptors
  `{name, description, argument_hint, completions}`. Names use the prompt-ID
  alphabet; descriptions are ≤4096 printable bytes, hints ≤256, completions
  ≤64 unique values ≤256. Control characters, duplicates, API v1 declarations,
  and declarations without the `commands` capability fail closed at install and
  lock decode.
- Metadata discovery (`harness extension commands`, `--rows`, `--json` and TUI
  refresh) never spawns sidecars. Rows are sorted by command name then extension
  id; first extension wins on duplicate names.
- Shared new-input expansion (`ask`, `resume`, JSON v2, TUI) checks enabled
  extension commands before prompt templates. Disabling the extension restores
  a same-ID prompt template; re-enabling restores extension precedence.
- Invocation sends the framed `commands` capability `call` operation with
  `{name, arguments}`. Raw arguments travel to the manager on stdin, never in
  argv. Responses must be exactly `{action: "prompt"|"message", text}` with
  non-empty ≤65536-byte text and no NUL. Both actions inject redacted text into
  the new user turn; prompt/message metadata is preserved through `NewInput`.
- TUI inline completion lists extension commands with argument hints and
  completes per-command `completions` values with Tab.
- The shared extension permission choke point is unchanged: commands from a
  network-permission extension are not auto-approved and fail closed until an
  explicit approval path is added for interactive commands.

## Fixture and tests

- `plugin/command_echo/` implements `echo` (`prompt`) and `notify` (`message`)
  over the `commands` capability with `hello` negotiation.
- `app/extension_commands.blood` covers row sorting/dedup, strict JSON decode,
  duplicate/key/control rejection, and response key validation.
- `app/extensions_tests.blood` covers manifest command validation (v1, missing
  capability, duplicate names/completions, control bytes, valid descriptor).
- `app/ui/run_tests.blood` covers extension command completion, argument
  completion/Tab insertion, reserved collisions, and extension precedence over
  prompt rows.
- `tests/extension_commands_integration.py` exercises install, manager rows,
  prompt and message injection through JSON v2, prompt-template fallback after
  disable, re-enable precedence, invalid manifest rejection, and direct framed
  `commands` call.

Observed after final edits:

```sh
python3 tests/extension_commands_integration.py ./harness ./harness-command-echo
# 11 extension command checks
python3 tests/extension_v2_integration.py ./harness ./harness-tool-echo
# ok: extension v2 tools protocol checks
python3 tests/extension_integration.py ./harness
# 15 extension CLI checks
blood test --timeout 60
# 542 passed, 0 failed
```

Measured sizes on this host:

- `harness` **2,051,824 B** (≤2,097,152 ceiling)
- `harness-runtime` **3,361,600 B** (≤3,407,872 ceiling)
- `harness-manager` **2,701,312 B**
- `harness-rpc` **1,920,352 B**
- `harness-command-echo` **258,536 B**

Remaining phase-10 extension work: dynamic command registration beyond static
manifest metadata, interactive network-command approval, shortcuts, hooks,
provider registration, MCP registration, session state, UI components, package
management, and lazy skills.
