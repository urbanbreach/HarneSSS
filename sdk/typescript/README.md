# HarneSSS extension SDK (TypeScript / Node ESM)

Dependency-free SDK for HarneSSS extension sidecars. It implements the `HNS1`
framed stdio transport and protocol v3 host callbacks so a Node extension can be
installed like any other sidecar.

## Framing

Each message is a 20-byte header followed by a UTF-8 JSON payload:

- bytes `0..4`: magic `HNS1`
- byte `4`: frame version `1`
- bytes `5..8`: reserved zeros
- bytes `8..16`: payload length as little-endian `u64`
- bytes `16..20`: CRC32C of the payload as little-endian `u32`

```js
import { encodeFrame, decodeFrame, FrameDecoder, crc32c } from "./index.js";

const frame = encodeFrame({ version: 1, id: 0, capability: "", operation: "hello", payload: "" });
const decoded = decodeFrame(frame); // { payload: Buffer, consumed: number } | null
const decoder = new FrameDecoder();
decoder.push(chunk); // returns one complete payload at a time via decoder.next()
```

## Defining an extension

Either declarative:

```js
import { defineExtension, serveExtension } from "@harness/extension-sdk";

const extension = defineExtension({
  capabilities: ["tools", "commands", "hooks", "providers", "mcp", "ui", "runtime", "action", "registry"],
  hooks: {
    input: (payload) => ({ action: "allow" }),
    before_tool_call: (payload) => {
      if (payload?.arguments?.text === "deny") return { action: "deny", reason: "denied" };
      return { action: "allow" };
    },
    after_tool_call: (payload) => ({ action: "allow" }),
    model_response: (payload) => ({ action: "allow" }),
  },
  tools: [
    {
      name: "echo_text",
      description: "Echo text",
      parameters: {
        type: "object",
        properties: { text: { type: "string" } },
        required: ["text"],
        additionalProperties: false,
      },
      async execute(args, ctx) {
        await ctx.getContext();
        ctx.ui.notify("echoing", "info");
        return { content: [{ type: "text", text: `echo:${args.text}` }], isError: false };
      },
    },
  ],
  commands: [
    {
      name: "echo",
      description: "Echo arguments as a message",
      argument_hint: "[text]",
      handler: (args) => ({ action: "message", text: args }),
    },
  ],
  providers: [
    {
      id: "extprov",
      api: "openai-completions",
      baseUrl: "http://127.0.0.1:9191/v1",
      models: [{ id: "ext-chat", name: "Ext Chat", contextWindow: 32000, maxTokens: 4096 }],
    },
  ],
  mcpServers: [
    { name: "ext_server", transport: "http", url: "http://127.0.0.1:9192/mcp", exposure: "direct" },
  ],
  renderers: [
    {
      kind: "renderer",
      render: () => ({
        version: 1,
        kind: "renderer",
        id: "rend1",
        renderer: { target: "tool", name: "echo_text", capability: "ui", operation: "render" },
        children: [{ kind: "text", id: "line1", text: "rendered tool" }],
      }),
    },
  ],
  onTick(payload, ctx) {
    ctx.ui.setStatus("tick", `now=${payload.nowMs}`);
    return { ok: true };
  },
});

serveExtension(extension);
```

Or with an imperative setup function:

```js
import { defineExtension, defineTool, serveExtension } from "@harness/extension-sdk";

const extension = defineExtension((api) => {
  const off = api.on("input", async (event, ctx) => ({ action: "allow" }));
  // off() removes only this registration; off also chains extension methods.

  api.registerTool(defineTool({
    name: "echo_text",
    description: "Echo text through protocol v3",
    parameters: { type: "object", properties: { text: { type: "string" } } },
    label: "Echo",
    annotations: { readOnlyHint: true },
    async execute(toolCallId, params, signal, onUpdate, ctx) {
      const info = await ctx.getContext(); // { cwd, workspace, extension, ... }
      await ctx.action.session.compact({ reason: "demo" });
      onUpdate({ text: "working" }); // sends tools/update to the host (best effort)
      return {
        content: [{ type: "text", text: `echo:${params.text}@${info.workspace}` }],
        details: { toolCallId },
        isError: false,
      };
    },
  }));
});

extension.registerCommand("echo", (args) => ({ action: "prompt", text: args }));
serveExtension(extension);
```

## Protocol v3

The sidecar answers `hello` with protocol `3` while keeping the v1 hello
envelope (`version: 1`, `payload` = JSON capability array, `protocol: 3`).
Requests are answered with the version of the incoming request; new hosts
negotiate `3`. Protocol messages carry a payload bounded by
`MAX_MESSAGE_BYTES` (1 MiB), separate from the 64 MiB frame decoder limit;
oversized outgoing responses become structured callback errors, while
oversized callbacks reject and oversized notifications/streams are dropped
before any frame is written.

Supported capability operations:

| capability | operations |
|---|---|
| `tools` | `list`, `call`, `prepare_arguments`, `prepare_loadout`, `reaches_tools`, `direct_call_error`, `update` |
| `commands` | `list`, `call`, `argument_completions` (aliases `completions`, `getArgumentCompletions`) |
| `hooks` | `input`, `before-tool`, `after-tool`, `user-shell`, `user-bash`, `model-response`, etc. (handlers match the host's wire operations: `tool_call`/`before_tool_call` → `before-tool`, `after_tool_call` → `after-tool`, `user_bash` → `user-bash`, `user_shell` → `user-shell`, other canonical events replace `_` with `-`) |
| `providers` | `models`, `list`, `refresh`, `auth`, `login`, `stream`, `complete`, `unregister` |
| `mcp` | `servers`/`getMcpServers` (plus sidecar `mcp.register`/`mcp.unregister` notifications) |
| `ui` | `render`, `transform`, `autocomplete`, `applyCompletion`, `shouldTriggerFileCompletion`, `terminal_input`, `custom` |
| `runtime` | `tick`, `events` (also dispatches inter-extension `events`) |

Handlers receive `(payload, ctx, meta)`. Tools return a string or a tool-result
envelope; commands return a string or `{ action: "prompt" | "message", text }`;
hooks return `{ action: "allow" | "modify" | "deny", ... }`.

### Tool definitions

Tool definitions accept all host descriptor metadata: `idempotent`,
`annotations` (`readOnlyHint`, `destructiveHint`, `idempotentHint`,
`openWorldHint`), `namespace`, `label`, `promptSnippet`, `promptGuidelines`,
`exposure`, `outputSchema`, `executionMode`, `defaultActive`, `reachesTools`,
and `constrainedSampling`. `defineTool` validates/normalizes a definition and
returns it for `registerTool` or declarative `tools`.

`execute` accepts either the new signature
`(toolCallId, params, signal, onUpdate, ctx)` (functions with 4+ parameters or
`executeSignature: "v2"`) or the legacy `(args, ctx, meta)`. `onUpdate` sends a
`tools`/`update` callback `{ tool, result }` to the host and ignores host errors.
Results normalize `content` text blocks, `structuredContent`, `details`,
`usage`, `terminate`, and `isError`.

Optional per-tool hooks are exposed through sidecar operations:

- `prepareArguments(args, ctx, meta)` → `tools`/`prepare_arguments` → `{ arguments }`
- `prepareLoadout(loadout, ctx, meta)` → `tools`/`prepare_loadout` → `{ descriptions, hiddenDeclarations }`
- `reachesTools(input, ctx, meta)` (or descriptor metadata) → `tools`/`reaches_tools` → `{ reaches: "all" | string[] }`
- `directCallError(name, loadout, ctx, meta)` → `tools`/`direct_call_error` → `{ error? }`

### Commands

`registerCommand` keeps every registration in `commandList` (duplicates are
preserved; the host applies suffixing) while `commands` maps the latest name to
its definition. Commands may define `getArgumentCompletions(args, ctx, payload)`
(sync or async) or static `completions`; the host queries dynamic completions
through the `commands` completion operation. `getCommands()` returns local
command descriptors.

## Context

Every handler receives a context object:

- `ctx.cwd`, `ctx.workspace`, `ctx.extensionId`, `ctx.mode`, `ctx.hasUI`,
  `ctx.provider`, `ctx.model`, `ctx.thinkingLevel`, `ctx.scopedModels`
- `ctx.getContext()` — v3 host callback returning the full host context and
  refreshing the properties above
- `ctx.isProjectTrusted()` — host callback `context`/`isProjectTrusted`
- `ctx.signal` — AbortSignal-like object (`aborted`, `addEventListener`) that
  aborts when the session stops or closes
- `ctx.ui.select(title, options, dialogOptions?)`, `ctx.ui.confirm(title, message, dialogOptions?)`,
  `ctx.ui.input(title, placeholder, dialogOptions?)`, `ctx.ui.editor(title, prefill, dialogOptions?)` —
  wait for the host's `callback_response`. Dialog options accept
  `{ timeout?, timeout_ms?, signal?, blockedKind?, blocked_kind? }`; the payload
  includes `timeout_ms`/`blocked_kind`, and an already-aborted local signal
  resolves the default `{ cancelled: true, ... }` result immediately.
- `ctx.ui.getEditorText()`, `getToolsExpanded()`, `setToolsExpanded(expanded)`,
  `setWorkingMessage(text)`, `setWorkingVisible(visible)`,
  `setWorkingIndicator(frames, intervalMs?)`, `setHiddenThinkingLabel(text)` —
  host UI callbacks
- `ctx.ui.getAllThemes()`, `getTheme(name?)`, `setTheme(name)` — theme objects
  expose `name`, `appearance`, `colors`, and render-side text helpers
  `fg(color, text)`, `bold`, `italic`, `underline`, `strikethrough`, `style`;
  host UI documents remain semantic (use theme tokens/styles, not ANSI)
- `ctx.ui.getEditorComponent()`, `setEditorComponent(component?)`,
  `ctx.ui.custom(factoryOrOptions, options?)` — declarative component document
  or factory returning a document (or `{ document, overlay, overlay_options }`);
  `custom` calls `ui`/`custom` and returns `{ action, value?, focus?, cancelled? }`
- `ctx.ui.addAutocompleteProvider(provider)` — stacks a provider; host
  `ui`/`autocomplete`, `applyCompletion`, and `shouldTriggerFileCompletion`
  requests delegate newest-first and fall through on `null`/`undefined`
- `ctx.ui.onTerminalInput(handler)` — handles host `ui`/`terminal_input`
  `{ data }` requests; return `true` or `{ consume: true }` to consume
- `ctx.ui.notify(message, type)`, `ctx.ui.setStatus(key, text)`,
  `ctx.ui.setWidget(key, lines)`, `ctx.ui.setHeader`, `ctx.ui.setFooter`,
  `ctx.ui.setTitle`, `ctx.ui.setEditorText`, `ctx.ui.pasteToEditor`,
  `ctx.ui.document`, `ctx.ui.component`, `ctx.ui.canvas` — existing UI
  notifications and helpers
- `ctx.action.session.compact()/new()/switch()/fork()/navigateTree()/rename()/label()/appendEntry()/appendUsage()/abort()/reload()/message()/setName()/setModel()/setThinking()/shutdown()/waitForIdle()/getContextUsage()/getSystemPrompt()/getSystemPromptOptions()/getMcpServers()/getCommands()/getSettings()`,
  `ctx.action.model.set()`, `ctx.action.thinking.set()`,
  `ctx.action.tools.setActive()/execute()/getActive()/getAll()`,
  `ctx.action.process.exec()` — enqueue a host action via an `action` callback.
  Include `wait_ms` (≤ 30000) in the payload (or use `ctx.action.wait(op, payload, waitMs)`)
  to have the host wait and return `{ status: "ok" | "error" | "timeout", id, result?, error? }`;
  without it the answer is `{ status: "queued", id }`
- `ctx.action.settings.get()` — read-only settings/context read
- `ctx.sessionManager` — read-only host callbacks: `getCwd()`, `getSessionDir()`,
  `getSessionId()`, `getSessionFile()`, `getSessionName()`, `getHeader()`,
  `getEntries()`, `getEntry(id)`, `getBranch(leaf?)`, `getTree()`,
  `getLeafId()`, `getLeafEntry()`, `getLabel(target)`, `buildContextEntries()`,
  `buildSessionProjection()`, `getSessionState()`
- `ctx.modelRegistry` — `getModel()`, `getProvider()`, `getThinkingLevel()`,
  `getScopedModels()`, `getProviderAuth(provider?)`, plus `streamSimple` /
  `stream` / `complete` which return structured `{ ok: false, error }` objects
  when the host reports that model streaming is unavailable
- `ctx.tools` — callable (`await ctx.tools()`) and `list`/`getTools`/`getAll`/
  `getActive`/`getActiveTools`/`execute`/`setActive`; `ctx.executeTool(name, args, { signal, onUpdate, timeout_ms?, parent_call_id? })`
  calls host `tools`/`execute` and normalizes host results/errors into
  `{ content, isError, structuredContent?, details?, usage?, nestedCalls? }`
- `ctx.isIdle()`, `ctx.hasPendingMessages()`, `ctx.abort()`, `ctx.shutdown()`,
  `ctx.getContextUsage()`, `ctx.compact()`, `ctx.getSystemPrompt()`,
  `ctx.getSystemPromptOptions()`, `ctx.waitForIdle()`, `ctx.newSession()`,
  `ctx.fork(entryId)`, `ctx.navigateTree(targetId)`, `ctx.switchSession(path)`,
  `ctx.reload()`, `ctx.getSettings()`, `ctx.exec(command, args, options)`
  (`{ stdout, stderr, code, killed, truncated }`), `ctx.sendMessage`,
  `ctx.sendUserMessage`, `ctx.appendEntry`, `ctx.appendUsage`,
  `ctx.setSessionName`, `ctx.getSessionName`, `ctx.setLabel`
- `ctx.registerTool/Command/Provider/McpServer/Renderer/Shortcut(...)` — dynamic
  registry callbacks to the host (`registry` capability); all require the
  extension manifest to declare `registry` (and `action` for actions). The
  callback carries the entry name at the top level and sends a host-shaped
  definition payload with identity fields (`name`/`id`), function handlers, and
  SDK-only aliases normalized or removed.

Callbacks use `CallbackRequest` frames with `version: 3` and `kind: "callback"`
and wait for the matching `CallbackResponse`. Errors reject with the host's
error message. An extension manifest must declare `action` and/or `registry`
for those callbacks to be authorized; otherwise the host answers with a
callback error while keeping the sidecar alive.

## Extension API methods

The object returned by `defineExtension` (and passed to `setup`) exposes the
full imperative API:

- `on(event, handler)` — returns an unsubscribe function that removes only that
  registration; the function inherits extension methods so it also chains
- `sendMessage(message, { deliverAs, triggerTurn, display, details, customType })`,
  `sendUserMessage(content, { deliverAs, expandPromptTemplates })`,
  `appendEntry(customType, data)`, `appendUsage(record)`,
  `setSessionName(name)`, `getSessionName()`, `setLabel(entryId, label?)`
- `exec(command, args, { signal, timeout, cwd, maxBuffer })` →
  `{ stdout, stderr, code, killed, truncated }` via host `process.exec`
- `getActiveTools()`, `getAllTools()`, `setActiveTools(active, inactive?)`
- `setModel(model)` → boolean, `getThinkingLevel()`,
  `setThinkingLevel(level)` → boolean
- `registerProvider(id, definition)` / `unregisterProvider(id)` — providers
  support `apiKey` (literal, `$ENV`/`${ENV}` interpolation, `!command`, or
  function), `headers`, `authHeader`, `models`, `refreshModels`, `oauth`,
  and `streamSimple`; sidecar `providers` dispatch handles `models`, `auth`,
  `login`, and `stream`
- `registerVirtualModel(definition)` / `unregisterVirtualModel(id)` — virtual
  model descriptors (`type: "virtual"`) merged into provider documents
- `registerMcpServer(definition)` / `unregisterMcpServer(name)` /
  `getMcpServers()` — local declarations plus `mcp.register` /
  `mcp.unregister` notifications and host `mcp`/`getMcpServers` reads
- `registerToolRenderer(resolver)` — `resolver(toolName, next)` chains tool
  renderers newest-first for `ui`/`render` target `tool`
- `registerMessageRenderer`, `registerEntryRenderer`,
  `registerMarkdownTransformer(transformer, { name?, messageTypes? })`
  (`messageTypes` filters transforms by payload message type), `registerShortcut`,
  `registerFlag`/`getFlag`/`getAllFlags`, `registerPendingNamespace`/
  `getPendingNamespaces`, `getCommands()`, `getSettings()`, `reload()`

## Extras

These helpers work identically in the Python SDK; all wire payloads are bounded.

### Flags

```js
const extension = defineExtension({
  flags: [
    { name: "verbose", description: "Verbose output", type: "boolean", default: false },
    { name: "mode", description: "Mode", type: "string", default: "fast" },
  ],
});
// or a map: flags: { verbose: { description, type, default } }
// or imperatively: extension.registerFlag("verbose", { type: "boolean", default: false });
```

`registerFlag(name, definition)` stores the local default and registers a
registry entry (`registry` callback, `kind: "flag"`,
`definition: { description, type: "boolean"|"string", default }`).
`await getFlag(name)` calls host callback `context`/`flag` with `{ name }`
(host answer `{ name, value }`) and falls back to the local default when the
host rejects or omits the flag. `await getAllFlags()` returns a plain object of
every registered flag's effective value. The manifest must declare `registry`
for registration; host flag reads use the `context` callback.

### Inter-extension events

```js
extension.events.on("build.finished", (data, ctx, meta) => console.log(meta.topic, data));
const delivered = await ctx.events.emit("build.finished", { ok: true });
```

Local handlers run first with `(data, ctx, { topic })`. `emit` then calls host
callback `events`/`emit` with `{ topic, data }` (best effort; resolves `true`
for local-only emits and whether the host accepted it, `false` on host error).
During `runtime` `tick`, the SDK dispatches the tick payload's `events` array to
local handlers before `tickHandlers`, then calls host callback `events`/`poll`
with `{ after: cursor }`, advances the stored cursor from the answer, and
dispatches the returned `events` before tick handlers. Event handlers
auto-add the `events` and `runtime` capabilities; the manifest must declare
`events` for host event callbacks.

### UI helpers, markdown, and renderers

```js
extension.registerEntryRenderer("summary", (payload, ctx, meta) => ({
  version: 1, kind: "notification", id: "sum1", title: payload.title, text: payload.text,
}));
extension.registerMessageRenderer("card", { version: 1, kind: "widget", id: "card1", children: [] });
extension.registerMarkdownTransformer((text, ctx) => text.toUpperCase(), { name: "md", messageTypes: ["assistant"] });
extension.registerComponent("panel", () => ({ kind: "component", children: [] }));
extension.registerToolRenderer((toolName, next) => {
  if (toolName !== "echo_text") return next();
  return (payload) => ({ version: 1, kind: "component", id: "echo-card", title: "", text: String(payload.text ?? ""), children: [] });
});

const canvas = ctx.ui.canvas(["row1", "row2"], { id: "cv" });
const component = ctx.ui.component({ id: "c1", text: "hello", children: [canvas] });
```

- `registerEntryRenderer(customType, renderer)` / `registerMessageRenderer` /
  `registerComponent` store a renderer target (`entry`, `message`, `component`)
  and queue a registry renderer descriptor (`{ target, capability: "ui", operation: "render" }`).
  A renderer may be a function or a static document. Host `ui`/`render`
  requests with `{ target: "entry", name: customType, title, kind, text, ... }`
  dispatch to the matching renderer; it receives the payload and may return a
  UI document or `{ text }` (wrapped into a document).
- `registerMarkdownTransformer(transformer, options = {})` (default name
  `"markdown"`) handles host `ui`/`transform` requests
  `{ target: "markdown", name, text, ... }`, calling `transformer(text, ctx, payload)`
  and returning `{ text }`. Unknown names and non-string results fail; output is
  bounded to 64 KiB. `options.messageTypes` leaves other message types
  unchanged.
- `ctx.ui.component(documentOrFn)` normalizes UI documents to kind `"component"`.
  `ctx.ui.canvas(rows, options)` returns `{ kind: "canvas", text: rows.join("\n"), ...options }`
  (bounded printable UTF-8, one `\n` per row). Canvas nodes are host-mediated
  bounded visuals; terminal styling stays host-controlled. Passing a component
  document to `ctx.ui.setWidget(key, doc)` / `ctx.ui.setHeader(doc)` /
  `ctx.ui.setFooter(doc)` sends a `ui.setWidget`/`ui.setHeader`/`ui.setFooter`
  notification with `{ document, widgetKey? }` so the host retitles and places
  it; `ctx.ui.document(doc)` sends a `ui.document` notification as-is.

### Pending namespaces

```js
const outcome = await ctx.registerPendingNamespace(
  { name: "demo.tools", description: "Demo tools" },
  async () => [{ name: "late_tool", description: "Late tool", execute: () => "ok" }],
);
// outcome: { name, description, status: "settled"|"rejected", registered: [...], error }
```

`registerPendingNamespace(namespace, ready, options?)` accepts a name string or
`{ name, description }`, registers registry entry `pending_namespace` with
`{ description }`, awaits `ready` (or uses the resolved value), registers any
returned array of tool definitions with `registry`/`tool`, and unregisters the
pending entry afterwards. Rejections are caught (no unhandled rejection),
recorded on the outcome, and still unregister the pending entry. Names are
bounded tokens (<= 64 chars) and at most 64 tools are registered.
`getPendingNamespaces()` returns the local status map. Declarative
`pendingNamespaces` (array or object) is supported; work queued during
`defineExtension` flushes at the first dispatched host request (never before
the `hello` answer).

## Self-test

```sh
/usr/bin/node sdk/typescript/self-test.mjs
```

The self-test verifies CRC32C/framing vectors, malformed frame rejection,
in-process coverage for flags, inter-extension events, markdown/entry
renderers, `ui.canvas`/`ui.component`, pending namespaces, plus extension API
support: unsubscribe handlers, tool metadata/prepare hooks/updates, duplicate
commands and argument completions, context session/model/tool APIs, UI
dialogs/options/themes/custom/autocomplete/terminal input, provider
auth/login/stream and virtual models, MCP notifications, and a child-process
v3 extension simulation covering hello, tools, commands, hooks, providers, MCP,
UI render, runtime ticks, UI/context/action/registry callbacks, and clean EOF
shutdown.
