# Plugin authoring

Plugins (extensions) are separate Blood binaries installed under `$XDG_CONFIG_HOME/harness/extensions/<id>/<version>/`. They speak a versioned frame protocol over stdin/stdout with the manager-side resident host. Installed plugins are **trusted user executables**, not sandboxed; see [permissions.md](permissions.md) for the enforced vs declarative boundary.

## Package layout and build

A copyable v2 starter lives in `templates/blood-plugin/` (buildable
`harness.plugin_template.main`, manifest skeleton, README). It dogfoods the
lightweight `harness.sdk.ext` (`sdk/ext/`) helpers for tool descriptors and
result envelopes; the main `harness.sdk` package additionally builds and
validates manifests, framed requests/responses, command/UI descriptors, and
conformance fixtures.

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

- `id`, `version`: `[a-z0-9._-]`, 1–64 chars, not `.`/`..`; `api_version` is `1` for v1 plugins and `1` or `2` for v2 plugins.
- `entry_point`: relative path only; no leading `/`, backslash, NUL, empty, `.` or `..` components; ≤256 chars. Installed under the immutable version directory and executed from the verified descriptor.
- `capabilities`: 1–64 tokens (`[a-z0-9._-]`, ≤64 chars, unique; encoded via `harness.extension.encode_capabilities`).
- `permissions`: allowlist `fs.read`, `fs.write`, `process`, `network`; no duplicates. `network` (and any `web-search` capability) requires explicit approval before spawn; fs/process permissions are declarative (no OS sandbox).
- `dependencies`: `id@version` pins; no self-dependency, duplicates, or empty parts. Enabled dependents protect updates/disable/remove.
- `sha256`: exactly 64 lowercase hex; verified at install/update/doctor and every call.
- `config_schema`: strict JSON object schema. Required shape: `{"type":"object","properties":{...}}` (at most 64 properties), optional `required` list, optional `additionalProperties: false`; no other root/property keys are accepted. Property types are `string` (optional `minLength`/`maxLength` up to 4096), `integer` (optional `minimum`/`maximum`), and `boolean`; properties may declare a bounded `enum` of matching scalar values and a printable `description` (≤256 chars). Unknown/duplicate properties, fractional bounds, invalid names, and schemas containing credential markers (`default`, `token`, `api_key`, `secret`, `password` in lowercased encoded text) are rejected.
- `commands` (optional, API v2 + `commands` capability): up to 64 static slash-command descriptors `{"name":"echo","description":"Echo an argument","argument_hint":"[text]","completions":["alpha","beta"]}`. Names use the prompt-ID alphabet; descriptions are ≤4096 printable bytes, hints ≤256, completions ≤64 unique values of ≤256 bytes. Control characters, duplicate names/completions, API v1 declarations, and declarations without the `commands` capability are rejected.

Plugin values are stored at `$XDG_CONFIG_HOME/harness/extension-config/<id>.json` (private directory mode 0700, file mode 0600, atomic writes). Strings must be printable and ≤4096 bytes; unknown/duplicate keys, wrong types, out-of-range values, symlinks, and wrong modes fail closed. Use the settings panel (plugin config rows, reload item, boolean/enum cycling) or the CLI:

```sh
harness extension config ID                 # render key=value fields
harness extension config ID --schema [--json]
harness extension config ID KEY=VALUE ...   # validate + write (required fields enforced)
harness extension config ID --json
harness extension config ID --reset
```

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

## Tool-provider protocol (API version 2)

API version 2 manifests use the same framed sidecar transport and permissions. A
plugin that declares the `tools` capability answers two operations:

- `operation: "list"`, payload `{}` or empty: payload is a JSON array of tool
  descriptors `{"name": "...", "description": "...", "parameters": <JSON Schema>}`.
- `operation: "call"`, payload `{"name": "<tool>", "arguments": {<object>}}`: payload is
  either a result envelope `{"content": [{"type": "text", "text": "..."}], "isError": false}`
  or a remote error.

`plugin/tool_echo/` is a minimal working Blood example. It can be exercised directly:

```sh
blood build --lto thin --opt 3 harness.plugin_tools.main -o harness-tool-echo
harness extension install manifest.json harness-tool-echo --json
harness extension call tool-echo tools list '{}' --json
harness extension call tool-echo tools call '{"name":"echo_text","arguments":{"text":"hi"}}' --json
```

Tool results are bounded JSON strings; model-schema registration and the single
permission path for extension tools are the runtime integration layer above this
protocol.

## Command-provider protocol (API version 2)

An API v2 manifest declares static command metadata in `commands` and the
`commands` capability. The sidecar answers `commands` `call` requests with
payload `{"name": "<command>", "arguments": "<raw argument text>"}` and returns
`{"action": "prompt"|"message", "text": "<injected text>"}` or a remote error.
Argument text is bounded to 65536 bytes with no NUL; injected text must be
non-empty and bounded the same way. The host validates the exact object keys
and action before injecting; command metadata is read from the manifest, so
completion does not spawn the plugin. `plugin/command_echo/` is the reference
fixture and `harness.sdk.ext.command_descriptor_with_completions`,
`command_call_payload`, `command_prompt_result`, and `command_message_result`
build the manifest/call/result shapes.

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
- Plugins can be listed read-only in the TUI with `/plugins`; extension-declared commands appear in slash completion (with argument completion) and take precedence over prompt templates. Malformed locks report an unavailable state and `harness doctor` diagnoses them.

## Testing a plugin

Use the gate/integration suites: `tests/extension_integration.py` (fixtures, trust, env scrub, concurrent mutation locking), `blood test app/extensions_tests.blood`, `tests/web_search_conformance.py`, `tests/web_search_modular.py`, and `tests/sidecar_integration.sh`. Add focused unit tests for protocol validation and any parser you add; keep host crypto out of production paths (use external `sha256sum` for SHA-256).
