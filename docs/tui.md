# TUI

`harness tui` runs the HarneSSS terminal UI with a retained differential
renderer, transcript virtualization, markdown/thinking rendering, code/table
blocks, themes, input editing, transcript search, pickers/overlays, extension
component rendering, image input, and status/notice areas. Keybindings, mouse,
paste, clipboard, modes, image entry, and terminal setup are documented in
[`docs/keybindings.md`](keybindings.md).

## Modes and entry points

- `harness tui` starts the alternate-screen fullscreen UI with mouse tracking.
- `harness tui --regular` (alias `--inline`) starts the inline UI with a
  bounded 16-row frame and no alternate screen or mouse tracking.
- `harness tui --fake` uses the deterministic local provider for offline
  rendering and PTY tests.
- Flags also include `--session NAME`, `--resume`, `--models PATTERNS`,
  `--system-prompt TEXT`, `--append-system-prompt TEXT`, and
  `--no-context-files`.

## Surfaces and states

Startup/banner (`HarneSSS` wordmark, version, hint line, expandable help and
loaded resource sections), transcript rows (user, assistant markdown, thinking,
tool call/result with diff coloring and collapse hint, permission prompt,
error, status), composer (multiline, undo/redo, history, external editor,
selection/copy/paste, pending image chip), autocomplete (slash commands,
extension commands/arguments, prompts, skills, `@files`), queue/steering
indicators, spinner/status, footer (cwd, branch, session, model, thinking,
context/token/cost usage), notices, transcript search, scrollbar, copy,
help/hotkeys/changelog/session info, and error rows.

## Pickers and overlays

- `/model` — current/scoped and catalog chat models with context/output limits,
  reasoning/image flags, pricing/cache/compat/request caps, and auth hints;
  accepts exact IDs, provider/id, fuzzy names, and `:thinking` suffixes.
- `/thinking` — all thinking levels with descriptions.
- `/resume` (session picker) — type-to-filter, `ctrl+s` name sort, two-step
  delete/`ctrl+d` for inactive sessions; current session deletion refused.
- `/tree` — session branches and in-file branch leaves.
- `/settings` — theme, thinking, visibility, padding, autocomplete count,
  scrollbar, startup quietness, queue modes, plugin configs and reload.
- `/theme` — built-in and user/workspace/package themes with live preview.
- `/login [PROVIDER [MODEL]]` — masked API-key entry stored mode 0600; input is
  never added to prompt history. `/logout` removes saved credentials.
- `/mcp` — configured server rows (including source when present), tools/log
  tails, reconnect, enable/disable, OAuth status/sign-in/sign-out, and exposure
  mutation. Sign-in begins host OAuth (`mcp auth begin --json`), shows the
  authorization URL and redirect URI, accepts a pasted redirect URL or code to
  complete, and cancels pending state with `escape` (`mcp auth cancel`).
  Exposure changes use `mcp get-exposure`/`mcp set-exposure` (`direct`,
  `deferred`, `codemode`, `hidden`). Interactive sign-in, completion, cancel,
  and daemon warm-up fail closed outside a TTY; read-only tools/log/status and
  exposure operations remain available. At TUI start in a TTY with configured
  MCP servers the host best-effort starts the shared resident daemon
  (`mcp daemon start --workspace W`) so `mcp_exchange` routes through the shared
  resident.
- `/trust` — grant/revoke workspace trust with explicit confirmation.
- `/export [FILE]` and `/share [FILE]` — with a file argument writes directly;
  without one opens a searchable dialog with metadata/actions for Markdown,
  JSONL, and HTML (share bundles redact secrets and refuse detected material;
  network upload requires explicit CLI approval).
- `/changelog` — searchable release notes.
- `/scoped-models`, `/plugins`, `/content`, `/pick`, `/hotkeys`, `/session`,
  `/help`, `/reload`, `/search`, `/next`, `/prev`, `/copy`, `/paste`.

## Extension UI components

Extensions cannot write terminal bytes. They declare renderers and return
bounded JSON component documents through the host-mediated manager route
(`harness extension ui descriptors --json` and
`harness extension ui render EXTENSION KIND --json`). The host validates safe
text, node/child/depth/byte limits, theme tokens, bounds, focusable ids, and
renderer descriptors before accepting a document.

`app/ui/extui.blood` adapts validated documents to the HarneSSS palette and
layout bounds:

- `dialog` and `picker` render as modal overlays with `tab`/arrows focus
  routing, `enter` submit/select, printable input and backspace for input
  nodes, and `escape` cancel.
- `header`, `footer`, and `editor` replace those layout regions.
- `notification` and `widget` render as bounded overlays.
- `renderer` documents replace tool or message rows by active descriptor
  `target`/`name`.
- `/extui EXTENSION KIND` loads one component document on demand through the
  host route; active renderer documents are prefetched on startup and
  `/reload`.

## Image entry and rendering

Images enter through `@path` mentions, pasted paths/`file://` URIs, or
`data:image/...;base64,...` tokens. The UI thread only records validated source
tokens; the worker reads bounded files, detects raster MIME, applies
`inputLimits.images` resizing/compression through the first-party image helper,
validates per-message/per-request counts and 6 MB/12 MB base64 bounds, and
attaches image blocks to the initial or follow-up agent turn. Oversized or
malformed entries fail closed with an error row; non-image `@file` mentions stay
literal. Pending images are limited to 16 per message and cannot be queued while
a turn is busy or another request is pending.

Placement helpers compute aspect-fit and center-cropped cell boxes. The TUI
host loop writes the selected terminal image protocol after each differential
frame flush through the terminal host (`Host.write`), saving and restoring the
cursor instead of injecting bytes into the text grid:

- `apc` (kitty graphics): base64 chunks of at most 4096 bytes with continuation
  (`m=1`/`m=0`), source rectangle (`x,y,w,h`) for `--crop`, and cell placement
  (`c,r`).
- `inline` (iTerm2 OSC 1337): `inline=1` with bounded cell width/height and raw
  size; source crop is not part of this protocol, so `--crop` falls back to an
  aspect-fit placement.
- `sixel`: bounded in-process PNG decoder (8-bit, non-interlaced, color types
  0/2/4/6) decodes the raster, applies the crop rectangle, resizes within a
  512-pixel side cap, quantizes to a 3-3-2 palette, and emits sixel bands.

Protocol selection is environment-driven with
`HARNESS_IMAGE_PROTOCOL=apc|inline|sixel|none` (or terminal capability
detection when unset). `/image [--crop] PATH` loads a bounded raster source and
shows a preview; pasting image tokens also previews the first source. `/image
clear` (or `/clear`) removes the placement with protocol-specific deletion
(APC delete command; line erases for inline/sixel) and forces a full grid
repaint so the erased cells are restored from the retained frame. Placement is
clamped to the live terminal size; oversized payloads (over 8 MiB) and
malformed rasters fail closed. Regular inline mode (`--regular`) suppresses
image emission, clears any active placement, and disables/clears mouse regions.
Rendering the transcript still shows bounded file/attachment markers and image
chips; arbitrary model/extension text never writes raw control sequences.

## Virtual model routing

Before each initial or follow-up user turn the TUI worker checks for a
configured virtual selection (non-fake providers). When present it reads the
active branch state from the session store (`store.router_state()`), calls the
host `load_provider_for_turn(workspace, HARNESS_ROUTER_CONTEXT, branch_state)`
resolver, persists the returned router state with `store.set_router_state`
before running the turn, and applies the resolved physical provider/model to
the agent turn while preserving freshly resolved instruction blocks. Resolution
or state-store failures fail closed with an error row and leave the session and
router state unchanged.

## Performance

The renderer keeps retained rows, virtualizes transcript rows, avoids
steady-frame allocation, bounds resize/Unicode work, streams output without
blocking input, and performs image validation/decode off the render path. PTY
measurements and budgets live in `evidence/phase15/tui-performance.md` and
`evidence/phase15/tui-performance.json`.

## Terminal integration

The TUI uses terminal capability queries to enable optional integrations:
desktop notifications (OSC 9/777/99) for approval/input prompts and turn
completion, OSC 7501 program status reports when the terminal answers the
support query, OSC 22 pointer changes over clickable mouse regions, and
multiplexer-aware OSC 52 clipboard output (tmux passthrough, GNU screen
252-byte DCS chunks). Auto-detected image protocols refuse tmux, screen,
Zellij, and disabled graphics rather than emitting swallowed sequences.

## Current boundaries

- Interactive drag is covered when a terminal delivers the dropped path as
  pasted text; a terminal-private drag protocol outside bracketed paste/OSC 52
  is not decoded.
- Bracketed paste above the terminal decoder's 1 MiB cap drains safely as an
  unknown event instead of inserting content.
- Sixel emission decodes PNG color types 0/2/4/6 at 8-bit non-interlaced depth;
  other encoded raster variants (JPEG/WebP/GIF sources or interlaced/16-bit
  PNGs) still preview through APC graphics or inline OSC where the terminal
  supports it, and fail closed for sixel.
- Inline OSC 1337 has no source-crop field; `--crop` is honored for APC and
  sixel and falls back to contain placement for inline.
- Component documents for dialogs/pickers/widgets/notifications are loaded on
  demand (`/extui`) or through host routes; extension-side automatic dialog
  requests are manager-defined.
- MCP OAuth browser loopback completion uses the manager's paste redirect/code
  path from the TUI; browser auto-return without paste is driven by the manager
  CLI login flow. Interactive sign-in requires stdin/stdout to be a terminal.
