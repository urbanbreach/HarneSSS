# Code Mode branch store evidence

Scope: `codemode.store-models` branch store portion (`store` / `load`); model
classifier/image APIs and extension-provided host functions remain open.

## Implemented surface

- `store(key, value)` stages a JSON-serializable value; `store(key, undefined)`
  stages a deletion; `load(key)` returns the current value or `undefined`.
- Pending writes are journaled in `.harness/codemode-pending-<stamp>` for the
  duration of one run and committed to the branch store only when the script
  returns successfully. Failed or timed-out runs discard pending writes.
- Store files live at `.harness/codemode-store/<branch>.json` by default (or
  `--store-dir DIR`). Branch selection comes from `--branch`, then
  `HARNESS_SESSION_BRANCH`, then `default`.
- Reads within a run observe pending overrides and deletions before the
  committed branch file.

## Limits and fail-closed behavior

- Key: 1–256 printable bytes (no control characters).
- Branch: 1–64 bytes, ASCII alphanumeric plus `-`, `_`, `.`, no `..`.
- Value: at most 262,144 characters per entry; pending entries at most 2,048.
- Branch store total: at most 1,048,576 characters of values and serialized
  output.
- Files are written mode `0600`; branch and pending reads use no-follow bounded
  regular-file reads (`read_regular_bounded_nofollow`, 2,000,000-byte cap).
- Store directory must be a real directory (`lstat`, symlinks rejected) at
  commit and load time. Corrupt JSON, duplicate keys, oversized entries, and
  non-file paths fail closed.
- Non-JSON values such as functions throw inside the script instead of being
  coerced.

## Verification

```sh
blood check codemode --all-errors
blood build harness.codemode.main --release -o harness-codemode
python3 tests/codemode_integration.py ./harness-codemode ./harness-tool
```

Current result: **72/72** Code Mode integration checks pass. Store-specific
checks cover:

- in-run store/load and cross-run persistence;
- branch isolation and non-default branch reload;
- pending override and deletion committed as `{}` after deleting the only key;
- empty-key rejection, invalid branch rejection (exit 2), non-JSON value
  rejection;
- failed run rollback and pending file cleanup;
- corrupt branch file refusal;
- symlinked branch file refusal;
- symlinked store directory refusal;
- mode `0600` on committed branch stores.

Helper size after this slice: `harness-codemode` **4,335,504 bytes** (release,
`--lto thin --opt 3`).

## Remaining for this row

- `models` classifier and image model APIs exposed to Code Mode.
- Extension-provided host functions and namespaces.
