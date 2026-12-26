# Extension session state (`extension.session-state`)

Implemented in `core/session/session.blood` and `core/session/redact.blood`:

- `AgentState` gains branch-scoped `custom_entries` (`CustomEntry { id, branch,
  kind, data }`), `custom_messages` (`CustomMessage { id, branch, name,
  content }`), `session_name`, and `labels` (`SessionLabel { target, label }`),
  all with defaults so existing snapshots decode unchanged.
- APIs: `append_custom_entry[_at_leaf]`, `append_custom_message[_at_leaf]`,
  `set_session_name`, `set_session_label`, `remove_session_label`,
  `labels_for_target`, `branch_custom_entries`, `branch_custom_messages`,
  `branch_contains_node`. Branch membership follows the tree path from the
  selected leaf; root-scoped entries (`branch=""`) appear on every branch.
- Validation bounds entries/messages/labels (256 each, payload 16 KiB, session
  name 64), rejects duplicate/cross-kind IDs, nonexistent branches, unsafe
  names/labels and malformed decoded state fail closed.
- Persistence: `encode_extension_state_payload` / `apply_extension_state_payload`
  / `append_extension_state` write full JSON state records in the existing
  framed JSONL session log format (`FORMAT_VERSION` + `'A'` + encoded
  `AgentState`), which `SessionStore.open` already replays. Redaction covers
  custom entry/message content, names, session name and branch summary/files.
- `state_at_leaf` clones custom state so branch views carry the full extension
  state.

Verification:

```sh
blood test core/session/session_tests.blood -k "extension"
blood test core/session/redact_tests.blood
```

Fixtures: the session-stream fixtures in `evidence/phase8/` plus the branch
round-trip in `core/session/session_tests.blood`; branch-scoped custom entry/
message/name/label and log-resume assertions live in the new extension session
state test. App-level snapshot preservation of extension fields can call these
core helpers from `app/session_store.blood` when that file's owner needs it.
