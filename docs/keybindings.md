# TUI keybindings, mouse, paste, and terminal setup

The terminal UI keeps a single keybinding matrix with validated user overrides,
mouse press/wheel regions, fullscreen and regular modes, paste/clipboard
fallbacks, suspend/resume, and image input paths.

## Default key matrix

| Action id | Default chord | Behavior |
| --- | --- | --- |
| `toggle-search` | `ctrl+shift+f` | Open transcript search |
| `interrupt` | `ctrl+c` | Cancel active turn/request; clear editor; twice exits |
| `exit` | `ctrl+d` | Exit when the editor is empty |
| `queue-follow-up` | `alt+enter` | Queue input as a follow-up while busy, otherwise submit |
| `edit-queued` | `alt+up` | Restore queued messages to the editor |
| `toggle-tools` | `ctrl+o` | Expand tools, startup help, and loaded resources |
| `toggle-thinking` | `ctrl+t` | Show or hide thinking blocks |
| `external-editor` | `ctrl+g` | Open the external editor for durable sessions |
| `suspend` | `ctrl+z` | Suspend to the shell for durable sessions |
| `kill-line` | `ctrl+k` | Delete to end of line |
| `paste-clipboard` | `ctrl+v` | Paste the internal clipboard |
| `cycle-model` | `ctrl+p` | Cycle scoped or previous models |
| `open-model` | `ctrl+l` | Open the model picker |
| `copy-assistant` | `ctrl+x` | Copy the last assistant message |
| `next-thinking` | `shift+tab` | Cycle thinking level |
| `complete` | `tab` | Complete commands, prompts, skills, and `@` files |
| `page-up` | `pageup` | Scroll transcript up |
| `page-down` | `pagedown` | Scroll transcript down |
| `scroll-bottom` | `ctrl+end` | Scroll to the newest row |
| `history-previous` | `up` | Previous input history entry (empty editor) |
| `history-next` | `down` | Next input history entry (empty editor) |
| `undo` | `ctrl+alt+z` | Undo the last editor edit |
| `redo` | `ctrl+alt+shift+z` | Redo the last undone editor edit |
| `help` | `f1` | Show active keys and slash commands |
| `new-line` | `shift+enter` | Insert a newline in the editor |
| `submit` | `enter` | Submit the editor input |
| `scroll-top` | unbound | Scroll to the beginning of the transcript |
| `session-new` | unbound | Start a new session |
| `session-tree` | unbound | Open the session tree |
| `session-fork` | unbound | Fork the current session |
| `session-resume` | unbound | Open the session resume picker |

Editor-local keys (`escape`, arrows, `home`/`end`, `backspace`, `delete`,
`ctrl+a/e/u/w/y`) remain in the composer widget. `escape` cancels the active
turn, overlay, picker, or search.

`keybindings.json` accepts both the flat reference map
(`{"app.session.new": "ctrl+shift+n", "tui.editor.pageUp": []}`) and the
versioned `{"version": 1, "bindings": {...}}` HarneSSS format (recommended when
using local action ids such as `session-new` or `open-model`). All reference
action ids from the reference 90-action keybinding reference are recognized; editor
movement/deletion/yank ids and model-panel/tree-filter ids are accepted
without failing the file, while host actions with native equivalents
(map navigation, session new/resume/tree/fork, model/thinking, copy/queue,
page/scroll, submit/newline, kill-line) apply their configured chords.
Empty lists disable an action's chords.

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
- Chords use lowercase modifiers in `ctrl`, `alt`, `shift` order and one key:
  `a-z`, `0-9`, `f1-f12`, or a named key (`enter`, `escape`, `tab`,
  `backspace`, `delete`, `insert`, `left`, `right`, `up`, `down`, `home`,
  `end`, `pageup`, `pagedown`, `space`). Letter/digit chords require `ctrl` or
  `alt`.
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
with a bounded 16-row frame, no alternate screen, and mouse tracking disabled.
`--fullscreen` restores the default when combining flags. `/session` reports
the active mode. Suspend (`ctrl+z`) and external editor (`ctrl+g`) return
through the same session reopen path with fresh instructions.

## Paste and clipboard

- Bracketed paste is decoded as one `Paste` event. Pasting an image path,
  `file://` URI, or `data:image/...;base64,...` token (single or newline list)
  attaches it as a pending image; mixed text falls back to the editor.
- Pasted text is sanitized against terminal hazards and inserted as one undoable
  edit. The terminal decoder accepts bracketed payloads up to 1 MiB; larger
  payloads drain as an unknown event and never leak keystrokes.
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
by extensions or arbitrary content. Exact residual capability: terminals that
drag files as a plain path paste are covered; a terminal that exposes drag only
as a private protocol event outside bracketed paste/OSC 52 is not detectable
from the supported decoder. Inline mode disables mouse press/wheel regions.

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
