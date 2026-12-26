# Session picker controls

`/resume` and `/tree` both use the manager-independent session picker in the TUI.

- Type-to-filter narrows session names and branch labels by substring.
- `ctrl+s` toggles ascending/descending name order for the current picker session.
- `delete` or `ctrl+d` marks a selected inactive session for deletion; a second press deletes its durable directory. Deleting the current session is refused.
- Deletion validates the session name, requires a regular session directory with only regular files and bounded entry count, refuses symlinks, and rebuilds the picker afterward.
- Fork/clone lineage (`from <parent>`), rename, and cwd-bound resume behavior are unchanged.

Verified by `blood test app/ui/sessions_tests.blood` and `app/ui/run_tests.blood` (`session picker sorts and deletes with confirmation`).
