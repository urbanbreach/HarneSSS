# Extension shortcuts and keybindings (API v2)

Scope: `extension.shortcuts-keybindings` — extensions declare keyboard
shortcuts and keybinding overrides with strict manifest validation, reserved
shortcut protection, conflict rejection/reporting, manager rows, and TUI
dispatch/reload. The row is complete for manifest-declared chords bound to an
extension command or an allowed built-in action; no override semantics for
reserved built-in TUI keys are implemented.

## Contract

- `ExtensionManifest.shortcuts` is an API v2-only addition requiring the
  `commands` capability and at most 32 entries. Each `ExtensionShortcutSpec` is
  `{chord, command?, action?}` with exactly one nonempty target. API v1,
  missing capability, missing/both targets, duplicate chords, oversized
  counts, and control bytes fail closed at install/update/lock decode;
  install/update diagnostics retain the existing `invalid extension manifest`
  prefix followed by the specific reason (for example
  `invalid extension manifest: extension shortcut chord is reserved by the TUI: ctrl+o`).
- Canonical chords use lowercase modifiers in fixed `ctrl+`, `alt+`, `shift+`
  order followed by one lowercase `a-z`/`0-9`, `f1`-`f12`, or named key
  (`enter`, `escape`, `tab`, `backspace`, `delete`, `insert`, `left`, `right`,
  `up`, `down`, `home`, `end`, `pageup`, `pagedown`, `space`). Letter/digit
  chords require `ctrl` or `alt`. Noncanonical order, uppercase modifiers,
  unknown keys, empty segments, whitespace/control bytes, and oversized chords
  fail with actionable diagnostics.
- `command` must reference a declared command in the same manifest and must
  not be a reserved built-in command name. `action` must be one of the bounded
  local built-in actions: `help`, `clear`, `pick`, `plugins`, `model`,
  `search`, `next`, `prev`, `copy`, `paste`, `content`, `settings`, `theme`,
  `thinking`, `hotkeys`, `session`, `reload`, `tree`, `scoped-models`, `trust`,
  `mcp`.
- Reserved built-in TUI chords (`ctrl+c`, `ctrl+d`, `ctrl+k`, `ctrl+l`,
  `ctrl+o`, `ctrl+p`, `ctrl+t`, `ctrl+v`, `ctrl+x`, `ctrl+z`, `ctrl+g`,
  `ctrl+end`, `ctrl+shift+f`, `alt+up`, `alt+enter`, `shift+enter`,
  `shift+tab`, `enter`, `escape`, `tab`, arrows, editing/navigation keys) are
  rejected. Built-in handlers also run before extension shortcut dispatch, so a
  reserved key keeps its production behavior even if state were injected by
  hand.
- Enabled, trusted extensions claiming the same chord conflict fail closed at
  install, update, or enable with the conflicting extension id. If a
  hand-edited/legacy lock contains a conflict, manager rows report it
  deterministically: rows sort by chord then extension id, the first row is
  active, and later rows carry `active=false` plus
  `conflict="conflicts with <extension>"`. Disabled/untrusted extensions are
  hidden.

## Manager and runtime surface

- `harness extension shortcuts [--rows|--json]` loads the lock only in the
  manager and emits normalized JSON rows
  `{extension, chord, kind, target, active, conflict}` or bounded plain text.
  Config values/secrets are never read or emitted.
- `harness extension commands --rows` additively includes
  `"shortcuts":[...]` alongside `commands`; strict decoding rejects unknown
  row keys, invalid arcs/chords, reserved chords, duplicate active chords, and
  malformed conflict text. The runtime never reads/parses the lock directly.
- TUI startup and `/reload` both replace cached commands and shortcut rows from
  the manager bundle. Conflict rows set
  `extension shortcut conflicts: N; run harness extension shortcuts --rows`;
  manager failure sets `extension shortcuts unavailable; run harness doctor`;
  a later healthy reload clears the stale shortcut notice.
- Key events are normalized to the same canonical chord text (including
  legacy ctrl-letter bytes and F1-F12) and matched only by active rows in normal
  mode. Matching rows submit `/<target>` through the existing submission path:
  extension commands travel through `Command.Prompt` / the worker expansion
  path, while allowed actions run the built-in local handler. Shortcuts are
  inactive while a permission decision is pending; menus/picker/search keep
  their own key handling.

## Fixtures and verification

- `app/extensions_tests.blood` covers chord grammar, reserved shortcuts,
  reserved command targets, allowed actions, duplicate chords, count bound,
  undeclared commands, API v1/capability failures, lock/decode round-trip,
  unknown fields, and install/enable conflict rejection.
- `app/extension_commands.blood` covers deterministic shortcut row ordering,
  conflict resolution/reporting, strict encode/decode, combined commands +
  shortcuts rows, and rejection of reserved/conflicting/malformed rows.
- `app/ui/run_tests.blood` covers canonical key-event mapping, command/action
  dispatch through submission, conflict rows not dispatching, permission
  suppression, reserved built-in key precedence, conflict notice/clear, and
  `/reload` clearing stale shortcuts.
- `tests/extension_shortcuts_integration.py` covers manager rows/plain/JSON,
  additive commands rows, no config-secret leakage, disable/enable, 17 invalid
  manifest diagnostics, install/enable conflict rejection, crafted-lock
  conflict rows, and a PTY TUI check for shortcut dispatch plus `/reload` hot
  reload.

Observed after final edits:

```sh
blood check --all-errors
# ok: check

BLOOD_NO_VERDICT_CACHE=1 blood test app/extensions_tests.blood app/extension_commands.blood app/ui/run_tests.blood --timeout 180
# 54 passed, 0 failed

python3 tests/extension_shortcuts_integration.py ./harness ./harness-command-echo
# 27 extension shortcut checks (includes TUI PTY dispatch/reload)

python3 tests/extension_commands_integration.py ./harness ./harness-command-echo
# 11 extension command checks

python3 tests/extension_integration.py ./harness
# 15 extension CLI checks

python3 tests/runtime_integration.py ./harness ./harness-runtime
# 44 runtime launcher checks

python3 tests/naming_audit.py ./harness
# ok: naming audit clean over 467 tracked text/commit/CLI inputs
```

The TUI proxy section of `tests/content_runtime_integration.py` (including the
added startup `extension commands --rows` call) passed; the full run later
stopped in `test_tui_post_user_persistence_warning_order` with an unrelated
`FileExistsError` on the pre-created session directory from concurrent
worktree changes outside this row.

Measured sizes on this host at the final rebuild:

- `harness` **2,374,400 B**
- `harness-manager` **3,156,232 B**
- `harness-rpc` **2,503,104 B**
- `harness-runtime` **3,249,960 B**
- `harness-command-echo` **258,536 B**

Remaining gaps/decisions: reserved built-in chords cannot be overridden by
extensions (intentional, preserving built-in shortcuts); shortcuts invoke their
target with empty arguments and only in normal TUI mode; conflict rows are
observable only for legacy/hand-edited locks because install/update/enable
reject active conflicts; user `keybindings.json` remapping is outside this
extension-manifest row. `harness-runtime` measured above is over the current
`bench/gates.sh` 3,145,728-byte cap in this shared worktree and needs the
parent's measured size decision.
