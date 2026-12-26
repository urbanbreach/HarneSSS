# Tool and MCP image results

Implemented tool image result plumbing with the existing image block and
redaction invariants:

- `harness.tools.ReadFile` and `Completion` carry `images`; `read_file` returns
  validated, bounded `ImageBlock`s for raster files and the agent tool outcome
  attaches them to the `ToolResult` message while keeping the text summary in
  `AgentEvent.ToolResult` (no event-shape change).
- Provider request encoders carry tool result images:
  - OpenAI chat: tool message stays text; images follow as a user content
    array (`Attachments returned by tool call(s):` + `image_url` data URLs).
  - Anthropic: `tool_result` content array with text + base64 image blocks;
    images in `ERROR` results are hoisted into the same user message.
  - Responses: `function_call_output.output` array of `input_text` + `input_image`.
  - Google: `functionResponse` followed by `inlineData` parts.
  - Bedrock: `toolResult.content` text + image blocks; error-result images are
    hoisted into the following user content.
- Unsupported live models reject image-bearing messages (including tool result
  images) explicitly before curl spawn via `ProviderSession.start`.
- `redact_message` now redacts image metadata (`kind`/`mimeType`) while
  preserving payload bytes; text fields and tool summaries remain redacted.
- MCP image resource/tool JSON output already preserves bounded image blobs
  (`mcp_render_resource_response` summary plus `--json` blob retention, 4 MiB
  line / 8 MiB total framing bounds); no new unbounded payload path was added.

Verification run:

```sh
blood test core/agent/agent_tests.blood -k "tool result messages"
# ok picked=1 executed=1 passed=1
blood test core/provider/provider_tests.blood -k "tool result image"
# ok picked=1 executed=1 passed=1
blood test core/session/redact_tests.blood
# ok picked=3 executed=3 passed=3
blood check --all-errors core/tools/read_file.blood core/agent/agent_tests.blood
# ok: check
```

Residual: MCP tool result temp-file truncation belongs to the separately tracked
`mcp.permissions-results` phase 14 row; this change keeps MCP outputs within
the existing 4 MiB/8 MiB frame bounds and preserves image payloads in JSON.
