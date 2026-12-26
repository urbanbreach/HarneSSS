# Sessions

HarneSSS has one durable session store shared by headless `ask`/`resume`, the TUI, and ACP. Sessions are optional; without `--session` persistence stays disabled.

## CLI and TUI

```sh
harness ask --json [--fake] [--yes] [--session NAME] [--resume] PROMPT...
harness resume [--fake] [--yes] --session NAME PROMPT...
harness tui [--fake] [--session NAME] [--resume]
```

- `--session NAME`: `NAME` is 1–64 characters from `[A-Za-z0-9_-]`.
- `--resume` requires `--session`; `harness resume` normalizes to the same `ask --json --resume` path. It rejects option-like prompt text only before `--`; after `--`, option-looking text is a literal prompt.
- Headless `ask --json` emits newline-delimited JSON events: `pending`, `thinking`, `text`, `permission`, `tool_result`, `done`, `error`, `cancelled`. `thinking` deltas are display-only reasoning and never enter durable conversation messages. Permission decisions go through the shared permission path; `--yes` approves write/shell/capability actions, while a missing approval fails closed without executing.
- TUI session commands include `/new [NAME]`, `/resume [NAME]`, `/name NEW`, `/fork [NAME]`, `/clone [NAME]`, `/tree`, `/compact`, `/export [FILE]`, `/share [FILE]`, `/session`, plus `/model [NAME]`, `/plugins`, `/content [list|select ID|deselect ID]`, `/pick`, `/search TEXT`, `/next`, `/prev`, `/copy [ROW]`, `/paste`, `/clear`, `/quit` (`/q`), and `/help`. `/fork`/`/clone` copy the durable session directory into a new branch with a bounded `branch.json` lineage sidecar and mode-0600 files, then switch to it; `/tree` opens the branch picker (ctrl+s toggles name sort, delete/ctrl+d removes an inactive session after a second confirmation press); the `/resume` picker has the same sort and delete controls; `/name` atomically renames an idle durable session; `/compact` forces a snapshot without deleting the full session record; `/export` and `/share` write bounded sanitized Markdown inside the workspace. `/plugins` is read-only while idle; `/content` edits selection persisted by the manager. Session slash/help output is untrusted text-safe.
- `--fake` uses a deterministic scripted provider (no network); fake sessions still exercise the real agent, permission, tool, and session paths.

## Storage layout and formats

State lives under the XDG state directory (`$XDG_STATE_HOME`, fallback `$HOME/.local/state`):

```text
$XDG_STATE_HOME/harness/sessions/<name>/
  session.log       # append-only length-framed records
  snapshot.bin      # versioned snapshot (format version 1)
  branch.json       # optional TUI branch lineage sidecar (version 1; parent/kind)
```

- Session format version is `1`; snapshot headers store offset, sequence, boundary-frame length, and prefix CRC32C. Changes to the format are versioned; do not hand-edit logs/snapshots. `branch.json` is optional UI lineage metadata (`version:1`, validated `parent`, `kind` `fork`/`clone`) and does not alter session framing; branch copies are bounded to 256 files / 256 MiB and mode-0600 files.
- Records are framed and checksummed with **CRC32C for accident detection** (not cryptographic authenticity). Side payloads larger than 64 KiB are written to versioned side files (up to `MAX_SIDE_BYTES`), referenced from records with bounded path/length validation; raw frame payloads are bounded (up to 64 MiB).
- Default resume re-decodes the snapshot boundary plus a bounded tail (up to 4 MiB) for fast startup. Explicit full-prefix verification (`verify_prefix`) rechecks the entire prefix and reuses that prefix for boundary validation. Cross-resume between old/new trees is tested byte-identically.
- Append is checked `sequence`/length framed; truncated tails are detected and refused or reported according to recovery rules; ambiguous mid-log corruption is refused rather than guessed. Sessions are guarded for concurrent writers where tested; non-cooperating same-user writers are outside the guarantee (see `docs/decisions.md` P5.5 residuals).
- A snapshot is refreshed after 8 delta batches and at terminal flush points. Compaction redacts state before writing. Unified session flushing: permission/tool-result/terminal boundaries batch deltas; initial state is snapshotted.

## Redaction and recovery semantics

- Provider secrets are read from the protected header file and redacted (exact substring) from stored snapshots/deltas, outgoing model history, NDJSON events, ACP messages, and TUI rendering. Injected content blocks never enter session snapshots/logs.
- Interrupted/cancelled operations are recorded as `uncertain` where appropriate and **never replayed**. On resume, the current turn budget applies; prior completed tool effects are not re-executed. Uncommitted operation records are reported without execution.
- A session open failure or state mismatch on `--resume` errors out (exit non-zero); it does not silently start a fresh session. `--session` without `--resume` starts/uses the named session as documented by the command path.

## ACP sessions

`harness-acp acp [--fake]` (or launcher `harness acp [--fake] [--yes]`) speaks newline-delimited JSON-RPC 2.0 over stdio: stdout carries only ACP messages (strict stdout hygiene).

- Implemented scope: `initialize` (protocol version negotiation), `session/new`, `session/prompt` with streamed `session/update`, `session/request_permission`, `session/cancel`, and `session/load` with history replay. Unsupported methods receive `-32601` and capabilities are advertised honestly.
- ACP sessions use store names `acp-<n>` and resume through the same session store as headless/TUI.
- `session/request_permission` supports `allow_once`, `reject_once`, `allow_always`, `reject_always` (nested `outcome`/`optionId` shape; malformed/flat shapes fail closed, no write). **allow-always/reject-always are per-session, in-memory, keyed by tool name only** — a later call of the same tool name is auto-decided without another prompt, regardless of path/arguments. See [permissions.md](permissions.md).
- Fake-provider ACP traces are asserted equivalent to CLI `ask --json` traces; cancellation while permission is unanswered blocks on input (no busy-spin), and broken stdout closes cleanly.

## Compaction and long outputs

Tool output is bounded before entering model context (`TOOL_CONTEXT_BYTES` and context budget in `core/agent/agent.blood`): large results are replaced/truncated with explicit notices, while large raw results may live in side files/session records. Session budgets and turn limits (`max_turns`, default 4, max 16) bound runaway loops. The provider stream is bounded per turn (8 MiB total read cap) and per SSE event (1 MiB), including bounded draining after early protocol stop markers.

## Inspecting and recovering

- Inspect session files under the state directory; use `harness resume --session NAME`/`harness tui --resume --session NAME` to continue.
- If a session is corrupt/truncated, the error path fails closed rather than replaying uncertain side effects; preserve the files for diagnosis and start a new session name if appropriate.
- Run the session conformance suites from [conformance-testing.md](conformance-testing.md) to validate the current build.
