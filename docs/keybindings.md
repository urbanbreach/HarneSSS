# TUI keybindings, mouse, paste, and terminal setup

The terminal UI keeps a single keybinding matrix with validated user overrides,
mouse press/wheel regions, fullscreen and regular modes, paste/clipboard
fallbacks, suspend/resume, and image input paths.

## Default key matrix

All 93 typed actions are wired to live behavior in the composer, pickers,
menus, tree, session list, scoped-model panel, search, and extension dialogs.
The default chords match the reference matrix except for three HarneSSS-specific
choices: transcript search is `ctrl+alt+f` (not `ctrl+shift+f`), tool/help
expansion is `alt+t` (not `ctrl+o`), and permission-mode cycling is `alt+p`.
`ctrl+o` remains bound to `app.tree.filter.cycleForward` while `/tree` is focused.

Core application chords:

| Action id | Default chord | Behavior |
| --- | --- | --- |
| `app.interrupt` | `escape` | Cancel active turn/request, dismiss inline completion while keeping the draft, clear a non-empty composer, restore queued input, or double-tap within 500 ms to open tree/fork/none (`doubleEscapeAction`) |
| `app.clear` | `ctrl+c` | Clear the composer; second press within 500 ms exits |
| `app.exit` | `ctrl+d` | Exit when the editor is empty (otherwise delete forward) |
| `app.suspend` | `ctrl+z` | Suspend to the shell for durable sessions |
| `app.editor.external` | `ctrl+g` | Open the external editor for durable sessions |
| `app.clipboard.pasteImage` | `ctrl+v` | Paste clipboard files, images, or text; large pastes collapse to markers |
| `app.model.select` | `ctrl+l` | Open the model picker |
| `app.model.cycleForward` | `ctrl+p` | Cycle scoped or previous models |
| `app.model.cycleBackward` | `ctrl+shift+p` | Cycle models backward |
| `app.thinking.cycle` | `shift+tab` | Cycle thinking level |
| `app.thinking.toggle` | `ctrl+t` | Show or hide thinking blocks |
| `app.permissions.cycle` | `alt+p` | Cycle the session permission mode (`ask`, `auto-edit`, `auto`, `read-only`) |
| `app.tools.expand` | `alt+t` | Expand tools, startup help, and loaded resources |
| `app.message.copy` | `ctrl+x` | Copy the last assistant message |
| `app.message.followUp` | `alt+enter` | Queue input as a follow-up while busy, otherwise submit |
| `app.message.dequeue` | `alt+up` | Restore queued messages to the editor |
| `tui.altScreen.search` | `ctrl+alt+f` | Open transcript search |
| `tui.altScreen.searchNext` | `enter`, `ctrl+g` | Next match while searching |
| `tui.altScreen.searchPrevious` | `shift+enter`, `ctrl+shift+g` | Previous match while searching |
| `tui.altScreen.searchClose` | `escape` | Close transcript search |
| `tui.altScreen.pageUp` / `pageDown` | `pageup` / `pagedown` | Scroll transcript by page |
| `tui.altScreen.previousPrompt` / `nextPrompt` | `ctrl+shift+up`/`ctrl+up`, `ctrl+shift+down`/`ctrl+down` | Jump between user prompts |
| `tui.altScreen.top` / `bottom` | `ctrl+home` / `ctrl+end` | Jump to transcript start/end |
| `tui.editor.undo` | `ctrl+-` | Undo the last editor edit |
| `tui.editor.yank` / `yankPop` | `ctrl+y` / `alt+y` | Paste and cycle killed text |
| `tui.editor.deleteWordBackward` / `Forward` | `ctrl+w`, `alt+backspace` / `alt+d`, `alt+delete` | Kill by word |
| `tui.editor.deleteToLineStart` / `End` | `ctrl+u` / `ctrl+k` | Kill to line start/end |
| `tui.editor.jumpForward` / `Backward` | `ctrl+]` / `ctrl+alt+]` | Jump to a character |
| `tui.input.newLine` | `shift+enter`, `ctrl+j` | Insert a newline in the editor |
| `tui.input.submit` | `enter` | Submit the editor input |
| `tui.input.tab` | `tab` | Complete commands, prompts, skills, and `@` files; `shift+tab` moves backward in pickers |
| `help` | `f1` | Show active keys and slash commands |

Session selectors (`/resume`, `/tree`) use `ctrl+p` path display, `ctrl+s`
sort, `ctrl+n` named-only filter, `ctrl+r` rename, `ctrl+d` delete, and
`ctrl+backspace` non-invasive delete. Tree navigation adds `ctrl+left`/`alt+left`
fold/up, `ctrl+right`/`alt+right` unfold/down, `shift+l` edit label, `shift+t`
toggle label ordinals, and `ctrl+d`/`ctrl+t`/`ctrl+u`/`ctrl+l`/`ctrl+a`/`ctrl+o`/
`ctrl+shift+o` filters. Scoped models adds `ctrl+a` enable all, `ctrl+x` clear
all, `ctrl+p` toggle provider, `alt+up`/`alt+down` reorder, and `ctrl+s` save.
Settings/thinking panels use `ctrl+s` to save; pickers use arrows/page keys,
`enter` to confirm, and `escape`/`ctrl+c` to cancel. Session new/tree/fork/resume
have no default chords but can be bound; double-escape defaults to opening the
tree, configurable as `tree`, `fork`, or `none` (settings menu or
`doubleEscapeAction` in the reference settings file).

`keybindings.json` accepts both the flat reference map
(`{"app.session.new": "ctrl+shift+n", "tui.editor.pageUp": []}`) and the
versioned `{"version": 1, "bindings": {...}}` HarneSSS format. Reference action
ids and native short aliases (`session-new`, `open-model`, `undo`, `help`, …)
resolve to the same typed actions; every recognized action is applied by its
respective context instead of being accepted as a no-op. Empty lists disable an
action's chords.

## `keybindings.json`

Locations, applied in order (later valid files override earlier ones):

- `$XDG_CONFIG_HOME/harness/keybindings.json` (or
  `~/.config/harness/keybindings.json`)
- `<workspace>/.harness/keybindings.json`

```json
{
  "version": 1,
  "bindings": {
    "toggle-tools": "alt+t",
    "open-model": "ctrl+m"
  }
}
```

Validation is strict and fail-closed:

- The file is a single bounded JSON object (16 KiB cap). Flat reference maps
  ignore unrecognized extension/model-panel action ids; versioned files require
  `version: 1` and a `bindings` object and reject unknown fields, duplicate
  fields, duplicate actions, unknown action ids, and trailing JSON.
- Chords normalize modifier order to `ctrl`, `alt`, `shift`, `super` and one
  key: `a-z`, `0-9`, `f1-f12`, a named key (`enter`, `escape`, `tab`,
  `backspace`, `delete`, `insert`, `left`, `right`, `up`, `down`, `home`,
  `end`, `pageup`, `pagedown`, `space`), or any printable ASCII symbol
  (`-`, `=`, `[`, `]`, `\`, `;`, `'`, `,`, `.`, `/`, `!`, `@`, `#`, `$`, `%`,
  `^`, `&`, `*`, `(`, `)`, `_`, `+`, `|`, `~`, `{`, `}`, `:`, `<`, `>`, `?`).
  User keybindings may bind any valid chord; extension shortcut manifests
  require lowercase/canonical modifier order and a non-shift modifier
  (`ctrl`, `alt`, or `super`) for printable single keys so extensions cannot
  hijack ordinary typing.
- Two actions may not share a chord. Invalid files at startup keep defaults
  with a notice; `/reload` preserves the previous valid matrix. `/reload`
  also refreshes extension shortcuts and UI renderer descriptors.
- Extension shortcut chords are declared separately in API v2 manifests and
  cannot bind TUI-reserved chords; active user bindings are checked first.

## Mouse regions

Mouse tracking is enabled in fullscreen mode and disabled automatically in
regular inline mode.

- Wheel scrolls menus and pickers by three rows and the transcript by three
  rows.
- Left press on a menu or picker row selects and activates/inserts that row.
- Left press on the transcript scrollbar track jumps to that scroll position.
- Left press on a permission prompt row resolves approval/rejection from the
  left/right halves (matching `y` approve and `n` reject).
- Regions are recorded during draw and hit-tested in zero-based terminal cell
  coordinates; no mouse action bypasses pending/permission/busy checks.

## Fullscreen and regular modes

`harness tui` defaults to the alternate-screen fullscreen renderer.
`harness tui --regular` (alias `--inline`) uses the regular inline renderer
with a full-height inline frame, no alternate screen, mouse tracking disabled,
and no inline image emission. It is not an append-only scrollback mode.
`--fullscreen` restores the default when combining flags. `/session` reports
the active mode. Suspend (`ctrl+z`) and external editor (`ctrl+g`) return
through the same session reopen path with fresh instructions.

## Paste and clipboard

- Bracketed paste is decoded as one `Paste` event. Pasting an image path,
  `file://` URI, or `data:image/...;base64,...` token (single or newline list)
  attaches it as a pending image; mixed text falls back to the editor.
- Pasted text is sanitized against terminal hazards and inserted as one undoable
  edit. The TUI host consumes streaming bracketed-paste chunks and assembles
  arbitrarily large pastes off the render path; unterminated pastes expire
  safely instead of inserting content.
- Copy writes the internal clipboard and OSC 52 (`ctrl+x`, `/copy [ROW]`, search
  copy). Under tmux the payload uses tmux passthrough, and under GNU screen it
  is chunked to 252-byte DCS frames. When OSC 52 is unavailable, fixed native
  clipboard tools are tried instead: `wl-copy`/`wl-paste` under Wayland,
  `xclip` under X11, or `termux-clipboard-set`/`termux-clipboard-get` under
  `$PREFIX/bin` on Termux. If native copy/paste is unavailable or the payload
  exceeds 1 MiB, internal copy is retained and `/paste` or `ctrl+v` inserts it.
  OSC 52 is never emitted inside an unsupported multiplexer pane.
- Suspend and resume use the normal job-control signal path and reopen the
  durable session with current configuration.

## Image input

Image entry accepts `@path` mentions in the composer, pasted paths/URIs, and
`data:image/...;base64,...` tokens (also covered by
`docs/tui.md`). Images are queued as short source tokens on the UI thread and
validated, decoded, resized/compressed, and counted off the render path in the
worker through the first-party `bimg` helper. Limits come from
`inputLimits.images` in the provider config: `maxPerMessage` (clamped to 16),
`maxWidth`/`maxHeight`, `maxBytes` (clamped to the 6 MB per-image transport
cap), `jpegQuality`, and the 12 MB per-message base64 cap. Oversized, malformed,
or non-image required entries fail closed with an error row; non-image
`@file` mentions stay literal for the normal prompt path.

Terminal image protocol selection (`HARNESS_IMAGE_PROTOCOL=apc|inline|sixel|none`
overrides environment detection) and placement helpers compute aspect-fit or
center-cropped cell boxes plus protocol payloads:

- APC graphics: base64 transfer with pixel size and `c`/`r` cell placement.
- Inline OSC 1337: base64 with `width`/`height` cell placement.
- Sixel: bounded indexed-palette encoder for decoded pixel paths.

The TUI renders a bounded attachment notice/editor chip and file markers in the
transcript; raw graphics emission is mediated by the host rather than written
by extensions or arbitrary content. Kitty OSC 72 drag-and-drop is negotiated
and decoded (URI-list image attachment or path/text insertion); terminals that
drag files as a plain path paste remain covered. Inline mode disables mouse
press/wheel regions.

## Terminal setup checklist

- Set `TERM` and `COLORTERM=truecolor` (or `NO_COLOR=1` to disable color).
- Terminals must support bracketed paste and OSC 52 for system clipboard;
  otherwise internal copy/paste remains available.
- Image protocols are auto-detected; auto-detection refuses tmux/screen/Zellij
  and disabled graphics, and explicit overrides remain available with
  `HARNESS_IMAGE_PROTOCOL`.
- Fullscreen mode requires alternate-screen and mouse-reporting support;
  `--regular` works without alternate screen and keeps a bounded inline frame.
- `HARNESS_GLYPHS` selects glyph coverage when auto-detection is insufficient.
- Desktop notifications (OSC 9/777/99) fire for approval/input prompts and turn
  completion when the terminal supports them; disable with
  `HARNESS_NOTIFICATIONS=off`.
- Terminals that answer the OSC 7501 query receive working/blocked/done/error
  program status, and OSC 22 changes the mouse pointer over clickable rows.
