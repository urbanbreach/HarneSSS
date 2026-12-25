# Plugin authoring

Plugins (extensions) are separate Blood binaries installed under `$XDG_CONFIG_HOME/harness/extensions/<id>/<version>/`. They speak a versioned frame protocol over stdin/stdout with the manager-side resident host. Installed plugins are **trusted user executables**, not sandboxed; see [permissions.md](permissions.md) for the enforced vs declarative boundary.

## Package layout and build

Official examples live in `plugin/echo/` and `plugin/web_search/`:

```text
plugin/echo/
  package.blood        # Package { name: "harness.plugin_echo", entry: "harness.plugin_echo.main" }
  main.blood           # protocol loop; runs with provide { std.sys.Host }
```

Build the entry exactly as installed:

```sh
blood build --lto thin --opt 3 harness.plugin_echo.main -o echo-entry
```

The manifest's `sha256` must be the lowercase hex SHA-256 of the exact entry binary bytes. Compute it with the audited host tool:

```sh
sha256sum echo-entry
```

The entry is later read from a no-follow descriptor, re-hashed with external `/usr/bin/sha256sum`, and executed through `/proc/self/fd/N` while that descriptor is held. Do not rely on pathname replacement or self-modification.

## Manifest

`manifest.json` is a strict JSON object (`deny_unknown_fields`, max 64 KiB):

```json
{
  "id": "echo",
  "version": "1.0.0",
  "api_version": 1,
  "entry_point": "bin/echo",
  "capabilities": ["echo"],
  "permissions": [],
  "dependencies": [],
  "sha256": "<64 lowercase hex chars for the exact entry bytes>",
  "config_schema": {"type": "object", "properties": {}}
}
```

- `id`, `version`: `[a-z0-9._-]`, 1–64 chars, not `.`/`..`; `api_version` must be `1`.
- `entry_point`: relative path only; no leading `/`, backslash, NUL, empty, `.` or `..` components; ≤256 chars. Installed under the immutable version directory and executed from the verified descriptor.
- `capabilities`: 1–64 tokens (`[a-z0-9._-]`, ≤64 chars, unique; encoded via `harness.extension.encode_capabilities`).
- `permissions`: allowlist `fs.read`, `fs.write`, `process`, `network`; no duplicates. `network` (and any `web-search` capability) requires explicit approval before spawn; fs/process permissions are declarative (no OS sandbox).
- `dependencies`: `id@version` pins; no self-dependency, duplicates, or empty parts. Enabled dependents protect updates/disable/remove.
- `sha256`: exactly 64 lowercase hex; verified at install/update/doctor and every call.
- `config_schema`: must be a JSON object; schemas containing credential markers (`default`, `token`, `api_key`, `secret`, `password` in lowercased encoded text) are rejected.

Project-origin plugins require explicit trust (`--project --trust-project` or `harness install --trust-project` with a trusted catalog/plan). Untrusted projects are reported and never executed.

## Protocol

Frames use the `harness.frame` format (`frame/frame.blood`): 20-byte header + payload.

| Field | Bytes | Value |
|---|---|---|
| Magic | 4 | `HNS1` |
| Version | 1 | `1` |
| Reserved | 3 | `0,0,0` |
| Payload length | 8 | little-endian `u64`, ≤ 1 MiB extension payload (frame max 64 MiB) |
| CRC32C | 4 | little-endian `u32` over payload (accident detection, not authenticity) |
| Payload | N | UTF-8 JSON object |

Extension request JSON (`version`, `id`, `capability`, `operation`, `payload`):

- Handshake: `{"version":1,"id":0,"capability":"","operation":"hello","payload":""}` → response payload is a JSON array of capability tokens (e.g. `["echo"]`).
- Call: `id > 0`, nonempty `capability` token, `operation` token; payload is an arbitrary string ≤ 1 MiB. `operation` must be `[a-z0-9._-]` ≤64 chars.
- Response: `{"version":1,"id":<same>,"ok":true|false,"payload":"<string>","error":"<string>"}`; successful responses have empty `error`; errors have empty `payload` and nonempty `error` (≤4096 bytes). Payload/error strings are JSON strings (escaped as needed).

The `echo` plugin implements this in `plugin/echo/main.blood` using `harness.frame` + `harness.extension` helpers. It answers `hello` with `["echo"]`, `remote-error` with a denied error, and otherwise requires `capability=="echo"` and `operation=="echo"`, echoing the payload.

## Install, trust, lifecycle, and calls

```sh
harness extension discover --json
harness extension install manifest.json entry-binary --json
harness extension install manifest.json entry-binary --project --trust-project --json
harness extension update manifest.json entry-binary --json
harness extension enable ID
harness extension disable ID
harness extension remove ID
harness extension call ID CAPABILITY OPERATION PAYLOAD [--yes] [--json]
harness extension doctor --json
```

- Mutations take an exclusive flock on the stable `guard.lock`; calls hold a shared lock and recheck lock/enable/trust/capability and the entry descriptor before exec. Mutations wait for active calls; a concurrent mutation after a call started does not retroactively invalidate the held entry fd.
- Identical reinstall is idempotent; immutable version content rejects differing bytes; interrupted writes heal only the missing counterpart. Updates/replacements that would break an enabled dependent are rejected.
- `--yes` authorizes network/web-search approval; non-network plugins still run with a fixed minimal environment. `HARNESS_CAPABILITY_TOKEN` is validated and passed only through the trusted web-search path; do not rely on inherited environment variables.
- Web-search configuration (`HARNESS_WEB_SEARCH_BASE_URL`, `HARNESS_WEB_SEARCH_AUTH_FILE`, `HARNESS_WEB_SEARCH_TIMEOUT_MS`) is validated in the app/runtime gate and inside the sidecar; see `plugin/web_search/` for a production network plugin (snapshotted auth fd, URL/auth/timeout bounds, loopback HTTP or HTTPS).
- Plugins can be listed read-only in the TUI with `/plugins`; malformed locks report an unavailable state and `harness doctor` diagnoses them.

## Testing a plugin

Use the gate/integration suites: `tests/extension_integration.py` (fixtures, trust, env scrub, concurrent mutation locking), `blood test app/extensions_tests.blood`, `tests/web_search_conformance.py`, `tests/web_search_modular.py`, and `tests/sidecar_integration.sh`. Add focused unit tests for protocol validation and any parser you add; keep host crypto out of production paths (use external `sha256sum` for SHA-256).
