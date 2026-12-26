# System prompt and context file evidence

Phase 10 `content.system-prompt-context` implementation.

## Sources and precedence

- **User files:** `<config home>/harness/SYSTEM.md` and `APPEND_SYSTEM.md`, read
  through the anchored no-follow content store reader when present.
- **Project files:** `<workspace>/.harness/SYSTEM.md` and `APPEND_SYSTEM.md`,
  read descriptor-relative beneath a freshly opened workspace root fd after
  verifying root dev/ino and no-follow path components.
- **Trust:** a present project `SYSTEM.md` or `APPEND_SYSTEM.md` requires an
  exact workspace trust grant; absent trust fails closed before the body is
  injected. Missing project files fall back to user files.
- **Precedence:** per filename, trusted project file overrides the
  corresponding user file; files are never combined.
- **Content frames:** kinds 5 (`SYSTEM.md`) and 6 (`APPEND_SYSTEM.md`) are
  bounded to 65,536 bytes each, included in aggregate frame limits, unique per
  frame, UTF-8/NUL-validated, and rejected by the runtime decoder if duplicated.
- **Empty-state read-only behavior:** user SYSTEM/APPEND files are still
  resolved without creating content state; project files fail closed when
  trust state is absent. AGENTS discovery keeps its existing trust gate.

## Prompt composition and reload

- `ProviderConfig` carries process-local `system_prompt_override`,
  `append_system_prompt`, and `no_context_files`.
- Base system prompt precedence: explicit `--system-prompt` override, then
  `SYSTEM.md` frame block, then the default prompt.
- Appends combine in order: `APPEND_SYSTEM.md` block(s), then explicit
  `--append-system-prompt`, separated by `\n\n`.
- Kinds 5/6 are skipped by `outgoing_messages` appended-block injection; they
  only shape the single base system message.
- TUI re-resolves content every submitted turn and `Agent.with_instructions`
  recomputes/replaces the base system message, so editing, removing, or
  revoking `SYSTEM.md`/`APPEND_SYSTEM.md` at the next preparation boundary takes
  effect. `Agent.resume` recomputes the base prompt from the current resolved
  config.

## Flags

Supported by `ask`, `resume`, `tui`, `rpc`, `json-v2`, and `acp` (launcher and
direct helpers where applicable):

- `--system-prompt TEXT` / `--system-prompt=TEXT`
- `--append-system-prompt TEXT` / `--append-system-prompt=TEXT`
- `--no-context-files`

Validation: nonempty, ≤65,536 bytes, no NUL; duplicate/missing values exit 2.
`--no-context-files` skips AGENTS discovery/trust in the manager runtime
snapshot (`content runtime --workspace W --frames --no-context-files`) while
SYSTEM/APPEND and selected content-store instructions still resolve.

## Verification

- `blood check --all-errors` → `ok`
- `blood test --timeout 90` → **526 passed, 0 failed**
  - includes content instruction kinds 5/6 and duplicate refusal;
  - `Agent.new` override/append, `Agent.with_instructions` reload/revocation,
    CLI override precedence, and empty instruction reset;
  - resume normalization for space/`=` flag forms.
- `tests/content_runtime_integration.py` → **241 checks passed**
  - user SYSTEM/APPEND composition;
  - untrusted project SYSTEM fail-closed, trusted project override precedence;
  - CLI override/append interaction with file blocks;
  - `--no-context-files` skipping untrusted AGENTS while keeping SYSTEM/APPEND;
  - TUI live prompt with `--no-context-files`, `--system-prompt`,
    `--append-system-prompt` against the scripted provider.
- `tests/rpc_integration.py` → passed, including flag acceptance and duplicate
  rejection.
- `tests/json_v2_integration.py` → **28 checks, 0 failures**, including flag
  acceptance and duplicate rejection.
- `tests/acp_integration.py` → **176 checks passed** (including launcher and
  direct ACP flag acceptance/rejection).
- `tests/ask_integration.sh` → passed (resume normalization and flag flow).

## Final audit and corner cases

- **Non-session injection:** the base system message (default, `SYSTEM.md`, or
  `--system-prompt` plus appends) is the existing first system message in the
  agent message vector and therefore round-trips in the session snapshot as
  before. Content-derived injected blocks (skills, prompts, AGENTS.md,
  SYSTEM.md, APPEND_SYSTEM.md) are never written to the session log or snapshot;
  `tests/content_runtime_integration.py` checks canaries against both files.
  `Agent.with_instructions` recomputes the base message on TUI per-turn reload,
  and `Agent.resume` recomputes it from current resolved content/config so
  revocation/removal takes effect without rewriting history.
- **Precedence and trust corners (now verified, 246 content runtime checks):**
  untrusted project `SYSTEM.md` still fails closed even with
  `--system-prompt` or `--no-context-files`; project `APPEND_SYSTEM.md` without
  project `SYSTEM.md` falls back to user `SYSTEM.md`; symlinked project
  `SYSTEM.md` and symlinked `.harness` directories fail closed; nested AGENTS
  root-to-leaf ordering and revoked trust remain covered.
