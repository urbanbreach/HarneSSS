# Blood SDK

HarneSSS is consumable as a Blood library in addition to its CLI, RPC, and ACP
boundaries. The SDK surface is the public core/app API used by the CLI itself:

| Concern | Public API |
|---|---|
| Agent loop | `harness.agent.Agent.new`, `Agent.resume`, `Agent.next`, `Agent.decide`, `Agent.follow_up`, `Agent.cancel`, `Agent.with_model`, `Agent.with_thinking`, `Agent.with_instructions`, `Agent.compact_now`, `Agent.snapshot`, `Agent.close` |
| Events | `harness.agent.AgentEvent` (`Pending`, `Thinking`, `Text`, `Retry`, `Usage`, `Permission`, `ToolResult`, `Done`, `Error`, `Cancelled`) from `Agent.next` |
| Provider config | `harness.provider.ProviderConfig.openai`, `.anthropic`, `.fake`, `.with_model`, `.with_thinking`, `.secrets`, `.valid_model` |
| Tools | `harness.tools.schemas_for`, `parse_action_for`, `start_action_for`, `Capabilities`, `CapabilitySpawn` |
| Durable sessions | `harness.app.SessionStore.open`, `.initialize`, `.record`, `.flush`, `.disabled_with_secrets`; `harness.session.AgentState`, `redact_agent_state` |
| Convenience loop | `harness.sdk.run_prompt` in `sdk/main.blood` |

## In-process example

`sdk/` is the dedicated `harness.sdk` package. It exposes the typed
`SdkRun`, `SdkProvider`, and `SdkToolOutcome` helpers plus wrappers for:
`provider_catalog()`, `open_session_state()`, `flush_session()`,
`resolve_resources()`, `instruction_blocks()`, `tool_names()`, `run_tool()`,
`event_name()`, `event_terminal()`, `event_json()`, `set_model()`,
`set_thinking()`, and `snapshot()`.

## Extension authoring helpers

`sdk/ext/` (`harness.sdk.ext`, depending only on `harness.frame` and
`harness.extension`) builds and validates the sidecar protocol shapes used by
Blood plugins so authors do not repeat framing or descriptor rules; the main
`harness.sdk` package adds `extension_manifest_json` plus the agent/app helpers:

- framing: `extension_request_frame`, `extension_response_frame`,
  `decode_extension_request_frame`, `decode_extension_response_frame`
- manifest: `extension_manifest_json` (returns canonical validated JSON)
- tools: `tool_descriptor`, `tools_list_payload`, `tool_call_payload`,
  `tool_result_text`
- commands/UI: `command_descriptor`, `ui_component_descriptor`
- conformance test harness: `ExtensionFixtureCase`, `conformance_fixtures`,
  `conformance_request_frame`, `conformance_matches`

The copyable starter is `templates/blood-plugin/` (buildable
`harness.plugin_template.main`, manifest skeleton, and README). Conformance
fixture data is recorded in `evidence/phase10/sdk-conformance.json`. The
template's manifest SHA-256 is a placeholder until you build the entry binary;
replace it with the exact lowercase hex SHA-256 before installing.

`sdk/main.blood` (example binary at `examples/sdk/main.blood`) exposes `run_prompt(config, workspace, prompt, approve_all) ->
SdkRun`, driving the agent loop with the scripted fake provider for
deterministic tests:

```sh
blood build --lto thin --opt 3 harness.sdk_demo.main -o harness-sdk-demo
cd /path/to/workspace          # contains LICENSE for the scripted fixture
PWD="$PWD" /path/to/harness-sdk-demo inspect
# {"status":"done","text":"Done","error":"","turns":1,"messages":5,...}
```

The helper handles `Permission` events with the explicit `approve_all` policy
and returns status, final text, turn/message counts, and token usage. For
streaming/custom approvals, drive `Agent.next` directly and call
`Agent.decide` on `Permission` events, as `app/ask.blood`, `app/rpc.blood`, and
`app/acp.blood` do.

## Boundaries

- The SDK links the runtime/agent library in process; it is not a stable ABI
  for non-Blood languages. Use ACP v1 (`harness acp`) or RPC mode
  (`harness rpc`) across language/process boundaries.
- Tools still pass through `parse_action_for` and `start_action_for`
  (`approved` argument); the host owns approval policy and secrets redaction
  (`SessionStore` applies redaction when recording/flushing).
- Session state is snapshotted with `Agent.snapshot`; pass it to
  `SessionStore` or `Agent.resume` for restart-safe sessions.
