# TUI

`harness tui` runs the HarneSSS terminal UI with a retained differential
renderer, transcript virtualization, markdown/thinking rendering, code/table
blocks, themes, input editing, transcript search, pickers/overlays, extension
component rendering, image input, and status/notice areas. Keybindings, mouse,
paste, clipboard, modes, image entry, and terminal setup are documented in
[`docs/keybindings.md`](keybindings.md).

## Modes and entry points

- `harness tui` starts the alternate-screen fullscreen UI with mouse tracking.
  When no valid provider/model credentials are configured yet (for example a
  fresh profile), it opens in a setup state with a warning notice above the
  composer instead of failing: run `/login` to authenticate a provider, then
  `/model` to choose a model. The notice clears once setup completes. Hard
  configuration errors still fail closed before the UI starts.
- `harness tui --regular` (alias `--inline`) starts the inline UI as a
  full-height frame with no alternate screen, mouse tracking, or inline image
  emission. It does not attempt true append-only scrollback; `tuiMode` in
  `settings.json` selects the default mode, and CLI flags (`--regular`,
  `--inline`, `--fullscreen`, `--tui-mode`) override it for that launch.
- `harness tui --fake` uses the deterministic local provider for offline
  rendering and PTY tests.
- Flags also include `--session NAME`, `--resume`, `--models PATTERNS`,
  `--permission-mode MODE`, `--system-prompt TEXT`, `--append-system-prompt TEXT`, and
  `--no-context-files`.

## Surfaces and states

Startup/banner (`HarneSSS` wordmark, version, hint line, expandable help and
loaded resource sections), transcript rows (user, assistant markdown, thinking,
tool call/result titled with the tool name and call path/command plus diff
coloring and collapse hint, permission prompt,
error, status), composer (multiline, undo/redo, history, external editor,
selection/copy/paste, pending image chip), autocomplete (slash commands,
extension commands/arguments, prompts, skills, `@files`), queue/steering
indicators, spinner/status, footer (cwd, branch, session, model, thinking,
current-context occupancy, cumulative token/cache/cost totals and active
permission mode), notices, transcript search, scrollbar, copy,
help/hotkeys/changelog/session info, and error rows. Menu surfaces show their
own notices, titles, and action-specific hints, and `/hotkeys` lists every active
chord alternative (including `unbound` actions) from the loaded keybinding matrix.

## Pickers and overlays

- `/model` — current/scoped models plus catalog chat models for authenticated
  providers, with context/output limits, reasoning/image flags,
  pricing/cache/compat/request caps, and auth hints; accepts exact IDs,
  provider/id, fuzzy names, and `:thinking` suffixes. Selecting a model
  persists the provider/model selection in `config.json` (mode 0600), both for
  same-provider switches and for switching to another authenticated provider;
  selecting the first model after login completes setup. Same-provider switches
  reload pricing, context window, and thinking metadata in place.
- `/thinking` — supported thinking levels for the active model with
  descriptions; cycling and `/thinking LEVEL` only accept levels the model
  supports, and unsupported requests clamp to the nearest supported level.
- `/resume` (session picker) — type-to-filter, `ctrl+p` path toggle, `ctrl+s`
  sort, `ctrl+n` named-only filter, `ctrl+r` rename, two-step `ctrl+d` delete
  and `ctrl+backspace` non-invasive delete for inactive sessions; current
  session deletion refused.
- `/tree` — session branches and in-file branch leaves with the current leaf
  selected, fold/unfold, labels, label-ordinal toggle, filters (`default`,
  `no-tools`, `user-only`, `labeled-only`, `all`, cycle forward/backward), and
  the branch-summary prompt (`No summary`, `Summarize`, custom instructions)
  when navigating away. Selecting a user message navigates before it and
  pre-fills that message in the composer.
- `/fork` — opens the user-message selector and creates a new durable session
  containing only the branch before the chosen message (pre-filling the chosen
  text). `/clone` duplicates the current durable session leaf.
- `/settings` — theme, thinking, permission mode, visibility, padding,
  autocomplete count, scrollbar (`auto`/`always`/`hidden`), startup quietness
  (`full`/`header`/`none`), hardware cursor, Markdown rendering, inline images,
  TUI mode, queue modes, double-escape action, plugin configs and reload.
  `shellPath` and `shellCommandPrefix` come from `settings.json` (sh-compatible
  shells only) and persist with TUI settings; invalid shell paths fall back to
  `/bin/sh` with no prefix.
- `/permissions [MODE]` — show or change the session permission mode
  (`ask`, `auto-edit`, `auto`, `read-only`); `alt+p` / `app.permissions.cycle`
  cycles modes. Changes are session-local and blocked while a permission
  prompt or prompt request is pending.
- `/theme` — built-in and user/workspace/package themes with live preview.
- `/login [PROVIDER [MODEL]]` — with no arguments opens a searchable provider
  chooser; `/login PROVIDER` opens account (OAuth browser/device flow) or API
  key login without requiring a model, and `/login PROVIDER MODEL` also saves
  that model selection. API-key input is masked and never added to prompt
  history; credentials are stored mode 0600. Without a model, run `/model`
  after login to choose one. `/logout` removes saved credentials.
- `/mcp` — configured server rows (including source when present), tools/log
  tails, reconnect, enable/disable, OAuth status/sign-in/sign-out, and exposure
  mutation. Sign-in begins host OAuth (`mcp auth begin --json`), opens the
  authorization URL when a desktop display is available, listens on the
  configured loopback callback port (default `127.0.0.1:8976`) to complete
  browser callbacks automatically, continues to accept a pasted redirect URL
  or code, and cancels pending state with `escape` (`mcp auth cancel`).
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
- Extension commands and shortcuts run in the TUI host process context: live
  `ctx.ui.*` callbacks from an executing extension enqueue validated bridge
  requests, appear as the same modal/dialog or non-blocking header/footer/
  widget/status/editor updates, and return structured responses to the waiting
  extension call.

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

- Kitty OSC 72 drag-and-drop is negotiated on TUI entry (`text/uri-list
  text/plain`), handles drag enter/leave/drop/data/error replies, attaches
  dropped image files, and inserts dropped local file paths or text into the
  composer. Terminals that deliver drops as plain path paste remain covered;
  other terminal-private drag protocols are not decoded.
- Streaming bracketed paste supports arbitrarily large payloads bounded only by
  process memory and per-frame span limits; an unterminated paste expires safely
  instead of inserting content.
- Sixel emission decodes PNG variants, JPEG, GIF, WebP, BMP, QOI, and PPM
  through the bounded first-party image decoder before palette quantization;
  sources beyond the pixel/emission bounds fail closed.
- Inline OSC 1337 has no source-crop field; `--crop` is honored by decoding the
  source, cropping to the placement rectangle, re-encoding a PNG, and sending
  that cropped raster (with contain fallback only when the source is
  undecodable or exceeds bounds).
- Component documents for dialogs/pickers/widgets/notifications are loaded on
  demand (`/extui`) or through host routes. A TUI session starts one persistent
  extension host daemon per enabled extension; `ctx.ui.*` callbacks from
  commands, shortcuts, hooks, tools, providers, and background `runtime.tick`
  timers are polled by the TUI host loop (including while idle) as modal
  components or notices, and structured responses are written back to the
  waiting extension bridge. Sidecars keep in-memory state and timers for the
  whole session; `/reload` restarts the session hosts.
- MCP OAuth browser loopback completion listens on the configured loopback
  callback port (default `127.0.0.1:8976`), opens the authorization URL when a
  desktop display is available, completes the callback automatically, and
  keeps redirect URL/code paste as the fallback for remote/SSH sessions.
  Interactive sign-in requires stdin/stdout to be a terminal.
