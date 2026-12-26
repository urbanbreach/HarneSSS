# Phase 10 Blood SDK catalog

`harness.sdk` supplies the in-process agent/session/tool helpers plus manifest authoring in `sdk/extension.blood`; the lightweight `harness.sdk.ext` package (`sdk/ext/`) supplies framing, descriptors, and conformance helpers without pulling in the app/core dependency graph:

| Area | SDK helpers |
|---|---|
| Framing | `extension_request_frame`, `extension_response_frame`, `decode_extension_request_frame`, `decode_extension_response_frame` (frame + strict extension validation, canonical JSON) |
| Manifest | `extension_manifest_json` (builds and validates id/version/API version, entry path, capability/permission allowlists, dependency pins, SHA-256, config schema restrictions; returns canonical JSON) |
| Tools | `tool_descriptor`, `tools_list_payload`, `tool_call_payload`, `tool_result_text` (v2 `tools/list` and `tools/call` payloads) |
| Commands | `command_descriptor` (name/description/argument hint) |
| UI | `ui_component_descriptor` (dialog/picker/notification/widget/header/footer/editor/custom descriptors; no raw terminal writes) |
| Test harness | `ExtensionFixtureCase`, `conformance_fixtures`, `conformance_request_frame`, `conformance_matches` (replay authoring cases through sidecar frames) |
| Plugin template | `templates/blood-plugin/` (buildable `harness.plugin_template` entry, manifest skeleton, README steps) |
| Conformance fixtures | `evidence/phase10/sdk-conformance.json` and `sdk/sdk_tests.blood` builders/round-trips |

## Verification

```sh
blood test sdk/sdk_tests.blood
blood build --lto thin --opt 3 harness.sdk_demo.main -o harness-sdk-demo
blood build --lto thin --opt 3 harness.plugin_template.main -o /tmp/harness-plugin-template
python3 tests/sdk_integration.py ./harness-sdk-demo
```

Observed:

- `blood test sdk/sdk_tests.blood` → 3 picked / 3 passed, including manifest validation/rejection, request/response framing round-trips, wrong-id rejection, tool/command/UI descriptor validation, and conformance fixture matching.
- Template build succeeded at 280,008 bytes; the template manifest with the real entry SHA-256 installed under an isolated HOME and answered `tools/list` plus `tools/call echo_text` with `template:hi` (template uses `harness.sdk.ext.tool_descriptor`, `tools_list_payload`, and `tool_result_text`).
- `tests/sdk_integration.py` passed (SDK demo event/tool/session surface).
- Authoring docs updated in `docs/sdk.md`, `docs/plugin-authoring.md`, and `templates/blood-plugin/README.md`.
