#!/usr/bin/env node
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { PassThrough } from "node:stream";
import { fileURLToPath, pathToFileURL } from "node:url";

import {
  crc32c,
  encodeFrame,
  decodeFrame,
  FrameDecoder,
  ExtensionSession,
  FrameError,
  PROTOCOL_V3,
  MAX_FRAME_PAYLOAD,
  MAX_MESSAGE_BYTES,
  defineExtension,
  defineTool,
  normalizeEventName,
} from "./index.js";

const checks = [];
function check(name, condition) {
  assert.ok(condition, `check failed: ${name}`);
  checks.push(name);
}
function checkEqual(name, actual, expected) {
  assert.deepEqual(actual, expected, `check failed: ${name}`);
  checks.push(name);
}

function framingTests() {
  checkEqual("crc32c vector", crc32c(Buffer.from("123456789")), 0xe3069283);

  const message = { version: 3, kind: "callback", id: 9, capability: "action", operation: "session.compact", payload: "{}" };
  const frame = encodeFrame(message);
  check("frame header bytes", frame.subarray(0, 4).toString("ascii") === "HNS1");
  check("frame version byte", frame[4] === 1 && frame[5] === 0 && frame[6] === 0 && frame[7] === 0);
  const payloadLength = Number(frame.readBigUInt64LE(8));
  check("frame length", payloadLength === Buffer.byteLength(JSON.stringify(message)));
  check("frame crc", frame.readUInt32LE(16) === crc32c(frame.subarray(20)));
  const decoded = decodeFrame(frame);
  check("frame decode complete", decoded !== null && decoded.consumed === frame.length);
  checkEqual("frame decode json", JSON.parse(decoded.payload.toString("utf8")), message);
  check("partial frame returns null", decodeFrame(frame.subarray(0, 12)) === null && decodeFrame(frame.subarray(0, frame.length - 1)) === null);

  const decoder = new FrameDecoder();
  const payloads = [];
  for (let index = 0; index < frame.length; index += 1) {
    decoder.push(frame.subarray(index, index + 1));
    for (;;) {
      const payload = decoder.next();
      if (payload === null) break;
      payloads.push(payload);
    }
  }
  check("byte-drip decode", payloads.length === 1 && decodeFrame(encodeFrame(payloads[0]))?.consumed === decodeFrame(encodeFrame(payloads[0]))?.consumed);
  checkEqual("byte-drip payload", JSON.parse(payloads[0].toString("utf8")), message);

  const badMagic = Buffer.from(frame);
  badMagic[0] = 0x58;
  assert.throws(() => decodeFrame(badMagic), (error) => error instanceof FrameError && error.code === "BAD_MAGIC");
  checks.push("reject bad magic");
  const badVersion = Buffer.from(frame);
  badVersion[4] = 2;
  assert.throws(() => decodeFrame(badVersion), (error) => error instanceof FrameError && error.code === "BAD_VERSION");
  checks.push("reject bad version");
  const badReserved = Buffer.from(frame);
  badReserved[6] = 1;
  assert.throws(() => decodeFrame(badReserved), (error) => error instanceof FrameError && error.code === "BAD_HEADER");
  checks.push("reject reserved header bytes");
  const badChecksum = Buffer.from(frame);
  badChecksum[badChecksum.length - 1] ^= 1;
  assert.throws(() => decodeFrame(badChecksum), (error) => error instanceof FrameError && error.code === "CHECKSUM");
  checks.push("reject bad checksum");
  const huge = Buffer.alloc(20);
  huge.write("HNS1", 0, 4, "ascii");
  huge[4] = 1;
  huge.writeBigUInt64LE(BigInt(MAX_FRAME_PAYLOAD + 1), 8);
  assert.throws(() => decodeFrame(huge), (error) => error instanceof FrameError && error.code === "TOO_LARGE");
  checks.push("reject oversized header");
}

const CANONICAL_HOOK_EVENTS = [
  "session_start", "session_end", "session_shutdown", "session_switch", "session_before_switch",
  "session_before_fork", "session_info_changed", "branch_switch", "session_before_compact",
  "session_compact", "session_compact_failed", "session_before_tree", "session_tree",
  "input", "before_agent_start", "agent_start", "agent_end", "agent_before_settle", "agent_settled",
  "turn_start", "turn_end", "context", "context_with_system", "message_start", "message_update",
  "message_end", "model_request", "model_response", "model_select", "thinking_level_select",
  "before_provider_headers", "before_provider_request", "after_provider_response",
  "provider_stream_event", "compaction", "tools", "tool_call", "tool_execution_start",
  "tool_execution_update", "tool_execution_end", "before_tool_call", "after_tool_call",
  "tool_result", "user_shell", "user_bash", "resources_discover", "project_trust",
  "mcp_servers_change", "cache_warming_decision", "ui_prompt_start", "ui_prompt_end", "config", "reload",
];

function expectedHookOperation(event) {
  if (event === "before_tool_call" || event === "tool_call") return "before-tool";
  if (event === "after_tool_call") return "after-tool";
  return event.replace(/_/g, "-");
}

function hookAliasTests() {
  checkEqual("canonical hook event count", CANONICAL_HOOK_EVENTS.length, 53);
  for (const event of CANONICAL_HOOK_EVENTS) {
    const expected = expectedHookOperation(event);
    checkEqual(`hook alias ${event}`, normalizeEventName(event), expected);
    checkEqual(`hook wire op ${expected}`, normalizeEventName(expected), expected);
  }
  checkEqual("tool_call maps to before-tool", normalizeEventName("tool_call"), "before-tool");
  checkEqual("user_bash maps to user-bash", normalizeEventName("user_bash"), "user-bash");
  checkEqual("user_shell maps to user-shell", normalizeEventName("user_shell"), "user-shell");
}

async function waitForFrames(frames, expected) {
  const deadline = Date.now() + 2000;
  while (frames.length < expected) {
    if (Date.now() > deadline) throw new Error(`timed out waiting for ${expected} frames; got ${frames.length}`);
    await new Promise((resolve) => setTimeout(resolve, 2));
  }
}

async function protocolLimitTests() {
  const input = new PassThrough();
  const frames = [];
  const output = {
    write(chunk) {
      frames.push(Buffer.from(chunk));
      return true;
    },
  };
  const extension = defineExtension({
    extensionId: "limit-ext",
    capabilities: ["tools", "hooks"],
    hooks: {
      tool_call: () => ({ action: "allow" }),
      user_bash: () => ({ action: "allow", alias: "user-bash" }),
    },
    tools: [
      {
        name: "huge",
        description: "Returns an oversized response",
        execute: () => "x".repeat(MAX_MESSAGE_BYTES + 1),
      },
    ],
  });
  const session = new ExtensionSession(extension, { input, output, callbackTimeoutMs: 1000 }).start();
  try {
    check("MAX_MESSAGE_BYTES is 1 MiB below frame limit",
      MAX_MESSAGE_BYTES === 1024 * 1024 && MAX_MESSAGE_BYTES < MAX_FRAME_PAYLOAD);
    const largeFrame = encodeFrame({ payload: "x".repeat(MAX_MESSAGE_BYTES + 1) });
    check("frame limit remains distinct from message limit",
      largeFrame.length > MAX_MESSAGE_BYTES && decodeFrame(largeFrame) !== null);
    const before = frames.length;
    check("oversized writeMessage rejected",
      session.writeMessage({
        version: PROTOCOL_V3,
        kind: "callback",
        id: 1,
        capability: "host",
        operation: "context",
        payload: "x".repeat(MAX_MESSAGE_BYTES + 1),
      }) === false);
    check("oversized notification rejected",
      session.notify("ui.notify", { message: "x".repeat(MAX_MESSAGE_BYTES + 1) }) === false);
    check("oversized stream chunk rejected",
      session.stream(1, 0, "x".repeat(MAX_MESSAGE_BYTES + 1), true) === false);
    check("stream sequence bound enforced", session.stream(1, 4096, "chunk", true) === false);
    await assert.rejects(
      session.callback("host", "context", { text: "x".repeat(MAX_MESSAGE_BYTES + 1) }),
      (error) => error instanceof FrameError && error.code === "TOO_LARGE",
    );
    checks.push("oversized callback rejected");
    checkEqual("rejected outgoing messages write no frames", frames.length, before);

    check("valid stream writes stream frame", session.stream(4, 0, "chunk", true) === true);
    const streamMessage = JSON.parse(decodeFrame(frames[frames.length - 1]).payload.toString("utf8"));
    checkEqual("stream wire shape",
      { kind: streamMessage.kind, id: streamMessage.id, seq: streamMessage.seq, payload: streamMessage.payload, final: streamMessage.final },
      { kind: "stream", id: 4, seq: 0, payload: "chunk", final: true });

    const responseStart = frames.length;
    input.write(encodeFrame({
      version: PROTOCOL_V3,
      id: 21,
      capability: "tools",
      operation: "call",
      payload: JSON.stringify({ name: "huge", arguments: {} }),
    }));
    await waitForFrames(frames, responseStart + 1);
    const response = JSON.parse(decodeFrame(frames[frames.length - 1]).payload.toString("utf8"));
    check("oversized response becomes structured error",
      response.ok === false && response.id === 21 && response.payload === ""
        && response.error.includes("exceeds") && response.version === PROTOCOL_V3 && response.protocol === PROTOCOL_V3);

    input.write(encodeFrame({ version: PROTOCOL_V3, id: 22, capability: "hooks", operation: "before-tool", payload: "{}" }));
    await waitForFrames(frames, responseStart + 2);
    const toolHook = JSON.parse(decodeFrame(frames[frames.length - 1]).payload.toString("utf8"));
    checkEqual("tool_call handler matches before-tool wire op", JSON.parse(toolHook.payload), { action: "allow" });

    input.write(encodeFrame({ version: PROTOCOL_V3, id: 23, capability: "hooks", operation: "user-bash", payload: "{}" }));
    await waitForFrames(frames, responseStart + 3);
    const bashHook = JSON.parse(decodeFrame(frames[frames.length - 1]).payload.toString("utf8"));
    checkEqual("user_bash handler matches user-bash wire op", JSON.parse(bashHook.payload), { action: "allow", alias: "user-bash" });

    input.write(encodeFrame({ version: PROTOCOL_V3, id: 24, capability: "hooks", operation: "user-shell", payload: "{}" }));
    await waitForFrames(frames, responseStart + 4);
    const shellHook = JSON.parse(decodeFrame(frames[frames.length - 1]).payload.toString("utf8"));
    checkEqual("user_shell wire op does not invoke user_bash handler", JSON.parse(shellHook.payload), { action: "allow" });
  } finally {
    session.stop();
  }
}

function childExtensionSource(indexUrl) {
  return `import { defineExtension, serveExtension } from ${JSON.stringify(indexUrl)};

const ext = defineExtension({
  extensionId: "demo-ext",
  capabilities: ["tools", "commands", "hooks", "providers", "mcp", "ui", "runtime", "action", "registry"],
  hooks: {
    input: (payload) => payload && payload.text === "deny"
      ? { action: "deny", reason: "input denied" }
      : { action: "allow" },
    before_tool_call: (payload) => ({ action: "allow" }),
  },
  tools: [
    {
      name: "echo_text",
      description: "Echo text through v3",
      parameters: {
        type: "object",
        properties: { text: { type: "string" } },
        required: ["text"],
        additionalProperties: false,
      },
      async execute(args, ctx) {
        const info = await ctx.getContext();
        const queued = await ctx.action.session.compact({ session: "demo" });
        const registered = await ctx.registerTool({
          name: "dynamic_tool",
          id: "ignored-tool-id",
          description: "Dynamic tool",
          parameters: { type: "object", properties: {} },
          idempotent: true,
          defaultActive: false,
          execute: () => "dynamic",
        });
        await ctx.registerCommand({
          name: "dynamic_cmd",
          id: "ignored-command-id",
          description: "Dynamic command",
          argumentHint: "[arg]",
          completions: ["red", "blue"],
          handler: () => ({ action: "prompt", text: "dynamic" }),
        });
        await ctx.registerProvider({
          id: "dynprov",
          name: "ignored-provider-name",
          api: "openai-completions",
          baseUrl: "http://127.0.0.1:9196/v1",
          models: [{ id: "dyn-chat", name: "Dyn Chat" }],
        });
        await ctx.registerMcpServer({
          name: "dyn_mcp",
          id: "ignored-mcp-id",
          transport: "http",
          url: "http://127.0.0.1:9197/mcp",
          timeoutMs: 3000,
          protocolVersion: "2024-11-05",
          exposure: "deferred",
          ignoredField: "drop",
        });
        await ctx.registerRenderer({
          name: "card",
          id: "ignored-renderer-id",
          target: "tool",
          capability: "ui",
          operation: "render",
          render: () => ({}),
        });
        await ctx.registerShortcut({
          name: "ctrl+alt+r",
          id: "ignored-shortcut-id",
          chord: "ctrl+alt+r",
          command: "dynamic_cmd",
        });
        ctx.ui.notify("echoing", "info");
        return {
          content: [{ type: "text", text: "echo:" + args.text + "@" + info.workspace + "@" + info.extension }],
          structuredContent: { queued, registered },
          isError: false,
        };
      },
    },
  ],
  commands: [
    {
      name: "echo",
      description: "Echo arguments",
      argument_hint: "[text]",
      handler: (args) => ({ action: "prompt", text: "cmd:" + args }),
    },
    {
      name: "choose",
      description: "Pick an option through the UI callback",
      handler: async (_args, ctx) => {
        const picked = await ctx.ui.select("Pick", ["a", "b"]);
        return { action: "message", text: JSON.stringify(picked) };
      },
    },
  ],
  providers: [
    {
      id: "extprov",
      api: "openai-completions",
      baseUrl: "http://127.0.0.1:9191/v1",
      models: [{ id: "ext-chat", name: "Ext Chat" }],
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
    ctx.ui.setStatus("tick", "now=" + payload.nowMs);
    return { ok: true, ticked: true };
  },
});

serveExtension(ext);
`;
}

const REGISTRY_KINDS = ["tool", "command", "shortcut", "provider", "mcp", "renderer"];
const REGISTRY_FIELDS = {
  tool: new Set(["description", "parameters", "idempotent", "annotations", "defaultActive"]),
  command: new Set(["name", "description", "argument_hint", "completions"]),
  shortcut: new Set(["chord", "command", "action", "kind", "target"]),
  mcp: new Set(["name", "transport", "command", "args", "env", "url", "headers", "enabled", "timeout_ms", "protocol_version", "exposure"]),
  renderer: new Set(["target", "capability", "operation"]),
};

function isPlainObject(value) {
  return value !== null && typeof value === "object" && !Array.isArray(value);
}

function registryObjectKeysValid(value, allowed) {
  return isPlainObject(value) && Object.keys(value).every((key) => allowed.has(key));
}

function validRegistryCommandText(value, maxLength) {
  if (typeof value !== "string" || value.length > maxLength) return false;
  for (let index = 0; index < value.length; index += 1) {
    const code = value.charCodeAt(index);
    if (code < 0x20 || code === 0x7f) return false;
  }
  return true;
}

function validateRegistryRegistration(request) {
  if (!isPlainObject(request)) return "registry request must be an object";
  if (!REGISTRY_KINDS.includes(request.kind)) return "unsupported extension registry kind";
  if (typeof request.name !== "string" || request.name.length === 0 || request.name.length > 128
      || request.name === "." || request.name === ".." || !/^[A-Za-z0-9._:+@-]+$/.test(request.name)) {
    return "invalid extension registry entry name";
  }
  const definition = request.definition;
  if (!isPlainObject(definition)) return "extension registry definition must be a JSON object";
  if (request.kind === "tool") {
    if (!registryObjectKeysValid(definition, REGISTRY_FIELDS.tool)) return "unknown registry tool field";
    if (definition.description !== undefined && typeof definition.description !== "string") return "invalid tool description";
    if (definition.parameters !== undefined && !isPlainObject(definition.parameters)) return "tool parameters must be an object";
    if (definition.idempotent !== undefined && typeof definition.idempotent !== "boolean") return "tool idempotent must be a boolean";
    if (definition.defaultActive !== undefined && typeof definition.defaultActive !== "boolean") return "tool defaultActive must be a boolean";
    if (definition.annotations !== undefined && !registryObjectKeysValid(definition.annotations, new Set(["readOnlyHint", "idempotentHint"]))) {
      return "unknown tool annotation field";
    }
    return "";
  }
  if (request.kind === "command") {
    if (!registryObjectKeysValid(definition, REGISTRY_FIELDS.command)) return "unknown registry command field";
    if (definition.name !== undefined && definition.name !== request.name) return "registry command name mismatch";
    if (definition.description !== undefined && !validRegistryCommandText(definition.description, 4096)) return "invalid command description";
    if (definition.argument_hint !== undefined && !validRegistryCommandText(definition.argument_hint, 256)) return "invalid command argument_hint";
    if (definition.completions !== undefined) {
      if (!Array.isArray(definition.completions) || definition.completions.length > 64) return "invalid command completions";
      const seen = new Set();
      for (const item of definition.completions) {
        if (!validRegistryCommandText(item, 256) || item.length === 0 || seen.has(item)) return "invalid command completion";
        seen.add(item);
      }
    }
    return "";
  }
  if (request.kind === "shortcut") {
    if (!registryObjectKeysValid(definition, REGISTRY_FIELDS.shortcut)) return "unknown registry shortcut field";
    for (const key of ["chord", "command", "action", "kind", "target"]) {
      if (definition[key] !== undefined && typeof definition[key] !== "string") return `invalid shortcut ${key}`;
    }
    const hasCommand = typeof definition.command === "string" && definition.command.length > 0;
    const hasAction = typeof definition.action === "string" && definition.action.length > 0;
    const kindTarget = (definition.kind === "command" || definition.kind === "action")
      && typeof definition.target === "string" && definition.target.length > 0;
    if ((hasCommand ? 1 : 0) + (hasAction ? 1 : 0) + (kindTarget ? 1 : 0) !== 1) {
      return "registry shortcut must bind exactly one target";
    }
    return "";
  }
  if (request.kind === "provider") {
    if (definition.providers !== undefined) {
      if (!registryObjectKeysValid(definition, new Set(["providers", "models"]))) return "unknown provider document field";
      if (!isPlainObject(definition.providers)) return "provider document providers must be an object";
      for (const entry of Object.values(definition.providers)) {
        if (!registryObjectKeysValid(entry, new Set(["baseUrl", "api", "models"]))) return "unknown provider entry field";
        if (typeof entry.baseUrl !== "string") return "extension provider requires baseUrl";
        if (typeof entry.api !== "string") return "extension provider requires api";
        if (entry.models !== undefined && !Array.isArray(entry.models)) return "provider models must be an array";
      }
      if (definition.models !== undefined && !Array.isArray(definition.models)) return "extension models must be an array";
      return "";
    }
    if (!registryObjectKeysValid(definition, new Set(["baseUrl", "api", "models"]))) return "unknown provider entry field";
    if (typeof definition.baseUrl !== "string") return "extension provider requires baseUrl";
    if (typeof definition.api !== "string") return "extension provider requires api";
    if (definition.models !== undefined && !Array.isArray(definition.models)) return "provider models must be an array";
    return "";
  }
  if (request.kind === "mcp") {
    if (!registryObjectKeysValid(definition, REGISTRY_FIELDS.mcp)) return "unknown MCP declaration field";
    if (definition.name !== undefined && definition.name !== request.name) return "MCP declaration name mismatch";
    if (definition.transport !== "stdio" && definition.transport !== "http") return "MCP declaration requires transport";
    if (definition.transport === "http" && typeof definition.url !== "string") return "HTTP MCP declaration requires url";
    if (definition.transport === "stdio" && typeof definition.command !== "string") return "stdio MCP declaration requires command";
    if (definition.args !== undefined && !Array.isArray(definition.args)) return "MCP args must be an array";
    if (definition.env !== undefined && !isPlainObject(definition.env)) return "MCP env must be an object";
    if (definition.headers !== undefined && !isPlainObject(definition.headers)) return "MCP headers must be an object";
    if (definition.enabled !== undefined && typeof definition.enabled !== "boolean") return "MCP enabled must be a boolean";
    if (definition.timeout_ms !== undefined && (!Number.isInteger(definition.timeout_ms) || definition.timeout_ms < 0)) return "MCP timeout_ms is invalid";
    if (definition.exposure !== undefined && !["direct", "deferred", "hidden"].includes(definition.exposure)) return "MCP exposure is invalid";
    return "";
  }
  if (!registryObjectKeysValid(definition, REGISTRY_FIELDS.renderer)) return "unknown renderer field";
  if (definition.target !== "tool" && definition.target !== "message") return "renderer payload requires target";
  if (definition.capability !== undefined && definition.capability !== "ui") return "renderer capability must be ui";
  if (definition.operation !== undefined && (typeof definition.operation !== "string" || definition.operation.length === 0 || definition.operation.length > 64)) {
    return "renderer operation is invalid";
  }
  return "";
}

function createHostConnection(child) {
  const decoder = new FrameDecoder();
  const responses = new Map();
  const callbacks = [];
  const notifications = [];
  const registryRequests = [];
  let nextCallbackResponseId = 1;
  const waiting = new Map();
  let stderr = "";

  child.stderr.on("data", (chunk) => {
    stderr += chunk.toString("utf8");
  });

  function write(message) {
    child.stdin.write(encodeFrame(message));
  }

  function waitForResponse(id, timeoutMs = 5000) {
    if (responses.has(id)) {
      const value = responses.get(id);
      responses.delete(id);
      return Promise.resolve(value);
    }
    return new Promise((resolve, reject) => {
      const timer = setTimeout(() => {
        waiting.delete(id);
        reject(new Error(`timeout waiting for response ${id}; stderr=${stderr}`));
      }, timeoutMs);
      waiting.set(id, { resolve, reject, timer });
    });
  }

  child.stdout.on("data", (chunk) => {
    decoder.push(chunk);
    for (;;) {
      const payload = decoder.next();
      if (payload === null) break;
      const message = JSON.parse(payload.toString("utf8"));
      if (message.kind === "callback") {
        callbacks.push(message);
        let payloadText = "{}";
        let ok = true;
        let error = "";
        if (message.capability === "context" && message.operation === "getContext") {
          payloadText = JSON.stringify({
            cwd: "/tmp/ws",
            workspace: "/tmp/ws",
            extension: "demo-ext",
            permission_mode: "auto",
            project_trusted: true,
          });
        } else if (message.capability === "action" && message.operation === "session.compact") {
          payloadText = JSON.stringify({ status: "queued", id: 7 });
        } else if (message.capability === "registry" && message.operation === "register") {
          const request = JSON.parse(message.payload);
          registryRequests.push(request);
          const validationError = validateRegistryRegistration(request);
          if (validationError.length > 0) {
            ok = false;
            payloadText = "";
            error = validationError;
          } else {
            payloadText = JSON.stringify({ status: "registered", kind: request.kind, name: request.name });
          }
        } else if (message.capability === "ui") {
          payloadText = JSON.stringify({ cancelled: false, value: "choice", confirmed: true });
        }
        write({
          version: message.version === 3 ? PROTOCOL_V3 : 2,
          kind: "callback_response",
          id: message.id,
          ok,
          payload: payloadText,
          error,
        });
        nextCallbackResponseId += 1;
        continue;
      }
      if (message.kind === "notification") {
        notifications.push(message);
        continue;
      }
      if (message.ok !== undefined && message.id !== undefined) {
        const entry = waiting.get(message.id);
        if (entry) {
          waiting.delete(message.id);
          clearTimeout(entry.timer);
          entry.resolve(message);
        } else {
          responses.set(message.id, message);
        }
      }
    }
  });

  return { write, waitForResponse, callbacks, notifications, registryRequests, stderr: () => stderr };
}

async function childProcessTests() {
  const directory = fs.mkdtempSync(path.join(os.tmpdir(), "harness-ts-sdk-"));
  const indexUrl = pathToFileURL(path.join(path.dirname(fileURLToPath(import.meta.url)), "index.js")).href;
  const scriptPath = path.join(directory, "extension.mjs");
  fs.writeFileSync(scriptPath, childExtensionSource(indexUrl), "utf8");

  const child = spawn("/usr/bin/node", [scriptPath], {
    stdio: ["pipe", "pipe", "pipe"],
    env: { PATH: "/usr/bin:/bin", HOME: directory },
  });
  const host = createHostConnection(child);

  try {
    host.write({ version: 1, id: 0, capability: "", operation: "hello", payload: "" });
    const hello = await host.waitForResponse(0);
    check("hello protocol v3", hello.protocol === 3 && hello.version === 1 && hello.ok);
    const capabilities = JSON.parse(hello.payload);
    for (const capability of ["tools", "commands", "hooks", "providers", "mcp", "ui", "runtime"]) {
      check(`hello advertises ${capability}`, capabilities.includes(capability));
    }

    host.write({ version: PROTOCOL_V3, id: 1, capability: "tools", operation: "list", payload: "{}" });
    const toolsList = await host.waitForResponse(1);
    check("tools/list v3 response", toolsList.ok && toolsList.version === 3 && toolsList.protocol === 3);
    const descriptors = JSON.parse(toolsList.payload);
    check("tools/list descriptor", descriptors.length === 1 && descriptors[0].name === "echo_text");

    host.write({
      version: PROTOCOL_V3,
      id: 2,
      capability: "tools",
      operation: "call",
      payload: JSON.stringify({ name: "echo_text", arguments: { text: "hi" } }),
    });
    const toolCall = await host.waitForResponse(2);
    check("tools/call ok", toolCall.ok && toolCall.version === 3);
    const toolResult = JSON.parse(toolCall.payload);
    check("tools/call context callback", toolResult.content[0].text === "echo:hi@/tmp/ws@demo-ext");
    check("tools/call action callback", toolResult.structuredContent.queued.status === "queued" && toolResult.structuredContent.queued.id === 7);
    check(
      "tools/call registry callback",
      toolResult.structuredContent.registered.status === "registered" &&
        toolResult.structuredContent.registered.kind === "tool" &&
        toolResult.structuredContent.registered.name === "dynamic_tool",
    );
    check("all callbacks use protocol v3", host.callbacks.length === 8 && host.callbacks.every((item) => item.version === 3 && item.kind === "callback"));
    check(
      "callback capabilities recorded",
      host.callbacks.some((item) => item.capability === "context" && item.operation === "getContext") &&
        host.callbacks.some((item) => item.capability === "action" && item.operation === "session.compact") &&
        host.callbacks.some((item) => item.capability === "registry" && item.operation === "register"),
    );
    checkEqual(
      "registry callback kinds",
      host.registryRequests.map((item) => item.kind).sort(),
      ["command", "mcp", "provider", "renderer", "shortcut", "tool"],
    );
    const registryByKind = new Map(host.registryRequests.map((item) => [item.kind, item]));
    const toolRegistration = registryByKind.get("tool");
    check(
      "tool registration keeps identity only at callback top level",
      toolRegistration.name === "dynamic_tool" && !("name" in toolRegistration.definition) && !("id" in toolRegistration.definition),
    );
    checkEqual(
      "tool definition payload keys",
      Object.keys(toolRegistration.definition).sort(),
      ["defaultActive", "description", "idempotent", "parameters"],
    );
    const commandRegistration = registryByKind.get("command");
    check(
      "command registration strips identity and maps argumentHint",
      commandRegistration.name === "dynamic_cmd"
        && commandRegistration.definition.argument_hint === "[arg]"
        && !("name" in commandRegistration.definition)
        && !("id" in commandRegistration.definition),
    );
    checkEqual(
      "command definition payload keys",
      Object.keys(commandRegistration.definition).sort(),
      ["argument_hint", "completions", "description"],
    );
    const providerRegistration = registryByKind.get("provider");
    check(
      "provider registration strips identity fields",
      providerRegistration.name === "dynprov"
        && !("name" in providerRegistration.definition)
        && !("id" in providerRegistration.definition),
    );
    checkEqual(
      "provider definition payload keys",
      Object.keys(providerRegistration.definition).sort(),
      ["api", "baseUrl", "models"],
    );
    const mcpRegistration = registryByKind.get("mcp");
    check(
      "MCP registration strips identity and normalizes camel aliases",
      mcpRegistration.name === "dyn_mcp"
        && mcpRegistration.definition.timeout_ms === 3000
        && mcpRegistration.definition.protocol_version === "2024-11-05"
        && !("name" in mcpRegistration.definition)
        && !("id" in mcpRegistration.definition)
        && !("ignoredField" in mcpRegistration.definition),
    );
    checkEqual(
      "MCP definition payload keys",
      Object.keys(mcpRegistration.definition).sort(),
      ["exposure", "protocol_version", "timeout_ms", "transport", "url"],
    );
    const rendererRegistration = registryByKind.get("renderer");
    check(
      "renderer registration emits host descriptor shape",
      rendererRegistration.name === "card"
        && !("name" in rendererRegistration.definition)
        && !("id" in rendererRegistration.definition)
        && !("kind" in rendererRegistration.definition)
        && !("render" in rendererRegistration.definition),
    );
    checkEqual(
      "renderer definition payload keys",
      Object.keys(rendererRegistration.definition).sort(),
      ["capability", "operation", "target"],
    );
    const shortcutRegistration = registryByKind.get("shortcut");
    check(
      "shortcut registration strips identity fields",
      shortcutRegistration.name === "ctrl+alt+r"
        && !("name" in shortcutRegistration.definition)
        && !("id" in shortcutRegistration.definition),
    );
    checkEqual(
      "shortcut definition payload keys",
      Object.keys(shortcutRegistration.definition).sort(),
      ["chord", "command"],
    );
    check(
      "notify notification emitted",
      host.notifications.some((item) => item.version === 3 && item.kind === "notification" && item.topic === "ui.notify" && JSON.parse(item.payload).message === "echoing"),
    );

    host.write({ version: PROTOCOL_V3, id: 3, capability: "commands", operation: "list", payload: "{}" });
    const commandsList = await host.waitForResponse(3);
    const commands = JSON.parse(commandsList.payload);
    const echoCommand = commands.find((item) => item.name === "echo");
    check("commands/list", commandsList.ok && commands.length === 2 && echoCommand && echoCommand.argument_hint === "[text]");

    host.write({ version: PROTOCOL_V3, id: 4, capability: "commands", operation: "call", payload: JSON.stringify({ name: "echo", arguments: "abc" }) });
    const commandCall = await host.waitForResponse(4);
    checkEqual("commands/call", JSON.parse(commandCall.payload), { action: "prompt", text: "cmd:abc" });

    host.write({ version: PROTOCOL_V3, id: 14, capability: "commands", operation: "call", payload: JSON.stringify({ name: "choose", arguments: "" }) });
    const chooseCall = await host.waitForResponse(14);
    const choosePayload = JSON.parse(chooseCall.payload);
    check("ui.select callback result", chooseCall.ok && choosePayload.action === "message" && JSON.parse(choosePayload.text).value === "choice");
    check(
      "ui callback uses protocol v3",
      host.callbacks.some((item) => item.version === 3 && item.capability === "ui" && item.operation === "select"),
    );

    host.write({ version: PROTOCOL_V3, id: 5, capability: "hooks", operation: "input", payload: JSON.stringify({ text: "deny" }) });
    const deniedHook = await host.waitForResponse(5);
    checkEqual("hook input deny", JSON.parse(deniedHook.payload), { action: "deny", reason: "input denied" });

    host.write({ version: PROTOCOL_V3, id: 6, capability: "hooks", operation: "before-tool", payload: "{}" });
    const allowedHook = await host.waitForResponse(6);
    checkEqual("hook before-tool allow", JSON.parse(allowedHook.payload), { action: "allow" });

    host.write({ version: PROTOCOL_V3, id: 7, capability: "providers", operation: "models", payload: "{}" });
    const providers = await host.waitForResponse(7);
    const providerDoc = JSON.parse(providers.payload);
    check("providers/models", providers.ok && providerDoc.providers.extprov.models[0].id === "ext-chat");

    host.write({ version: PROTOCOL_V3, id: 8, capability: "mcp", operation: "servers", payload: "{}" });
    const servers = await host.waitForResponse(8);
    const serverList = JSON.parse(servers.payload);
    check("mcp/servers", servers.ok && Array.isArray(serverList) && serverList[0].name === "ext_server");

    host.write({ version: PROTOCOL_V3, id: 9, capability: "ui", operation: "render", payload: JSON.stringify({ kind: "renderer" }) });
    const uiRender = await host.waitForResponse(9);
    const uiDoc = JSON.parse(uiRender.payload);
    check("ui/render", uiRender.ok && uiDoc.kind === "renderer" && uiDoc.id === "rend1" && uiDoc.children.length === 1);

    host.write({ version: PROTOCOL_V3, id: 10, capability: "runtime", operation: "tick", payload: JSON.stringify({ nowMs: 123, intervalMs: 100 }) });
    const tick = await host.waitForResponse(10);
    const tickPayload = JSON.parse(tick.payload);
    check("runtime/tick", tick.ok && tickPayload.ok === true && tickPayload.ticked === true);
    check(
      "tick setStatus notification",
      host.notifications.some((item) => item.kind === "notification" && item.topic === "ui.setStatus" && JSON.parse(item.payload).statusText === "now=123"),
    );

    host.write({ version: PROTOCOL_V3, id: 11, capability: "tools", operation: "list", payload: "{}" });
    host.write({ version: PROTOCOL_V3, id: 12, capability: "commands", operation: "list", payload: "{}" });
    const [pipelinedTools, pipelinedCommands] = await Promise.all([host.waitForResponse(11), host.waitForResponse(12)]);
    check("pipelined requests", pipelinedTools.ok && pipelinedCommands.ok);

    host.write({ version: PROTOCOL_V3, id: 13, capability: "tools", operation: "missing", payload: "{}" });
    const unsupported = await host.waitForResponse(13);
    check("unknown operation error", !unsupported.ok && unsupported.error.includes("unsupported"));

    const exitCode = await new Promise((resolve, reject) => {
      const timer = setTimeout(() => reject(new Error("child did not exit after stdin EOF")), 5000);
      child.once("close", (code) => {
        clearTimeout(timer);
        resolve(code);
      });
      child.stdin.end();
    });
    checkEqual("child clean exit", exitCode, 0);
  } finally {
    try {
      child.kill("SIGKILL");
    } catch {}
    fs.rmSync(directory, { recursive: true, force: true });
  }
}

function createInProcessHost() {
  const input = new PassThrough();
  const decoder = new FrameDecoder();
  const responses = new Map();
  const waiting = new Map();
  const state = {
    callbacks: [],
    registryRequests: [],
    unregisterRequests: [],
    pollRequests: [],
    requests: [],
    notifications: [],
    callbackResponses: new Map(),
    flagValues: new Map(),
    emitFail: false,
    pollEvents: [],
    pollCursor: 7,
    nextEventSeq: 1,
  };
  const output = {
    write(chunk) {
      decoder.push(chunk);
      for (;;) {
        const payload = decoder.next();
        if (payload === null) break;
        const message = JSON.parse(payload.toString("utf8"));
        state.requests.push(message);
        if (message.kind === "callback") {
          state.callbacks.push(message);
          let ok = true;
          let payloadText = "{}";
          let error = "";
          let cbPayload = {};
          try {
            cbPayload = message.payload ? JSON.parse(message.payload) : {};
          } catch {
            cbPayload = {};
          }
          const responseKey = `${message.capability}/${message.operation}`;
          if (state.callbackResponses.has(responseKey)) {
            const configured = state.callbackResponses.get(responseKey);
            const value = typeof configured === "function" ? configured(cbPayload, message) : configured;
            if (value && typeof value === "object" && typeof value.__error === "string") {
              ok = false;
              payloadText = "";
              error = value.__error;
            } else {
              payloadText = JSON.stringify(value === undefined ? {} : value);
            }
          } else if (message.capability === "action") {
            payloadText = JSON.stringify({ status: "queued", id: 1 });
          } else if (message.capability === "context" && message.operation === "flag") {
            if (state.flagValues.has(cbPayload.name)) {
              payloadText = JSON.stringify({ name: cbPayload.name, value: state.flagValues.get(cbPayload.name) });
            } else {
              ok = false;
              payloadText = "";
              error = "unknown flag";
            }
          } else if (message.capability === "registry" && message.operation === "register") {
            state.registryRequests.push(cbPayload);
            payloadText = JSON.stringify({ status: "registered", kind: cbPayload.kind, name: cbPayload.name });
          } else if (message.capability === "registry" && message.operation === "unregister") {
            state.unregisterRequests.push(cbPayload);
            payloadText = JSON.stringify({ status: "unregistered", kind: cbPayload.kind, name: cbPayload.name });
          } else if (message.capability === "events" && message.operation === "emit") {
            if (state.emitFail) {
              ok = false;
              payloadText = "";
              error = "emit rejected";
            } else {
              payloadText = JSON.stringify({ seq: state.nextEventSeq });
              state.nextEventSeq += 1;
            }
          } else if (message.capability === "events" && message.operation === "poll") {
            state.pollRequests.push(cbPayload);
            payloadText = JSON.stringify({ events: state.pollEvents, cursor: state.pollCursor });
          }
          input.write(encodeFrame({
            version: message.version === 3 ? PROTOCOL_V3 : 2,
            kind: "callback_response",
            id: message.id,
            ok,
            payload: payloadText,
            error,
          }));
          continue;
        }
        if (message.kind === "notification") {
          state.notifications.push(message);
          continue;
        }
        if (message.ok !== undefined && message.id !== undefined) {
          const waiter = waiting.get(message.id);
          if (waiter) {
            waiting.delete(message.id);
            clearTimeout(waiter.timer);
            waiter.resolve(message);
          } else {
            responses.set(message.id, message);
          }
        }
      }
      return true;
    },
  };
  function waitForResponse(id, timeoutMs = 3000) {
    if (responses.has(id)) {
      const value = responses.get(id);
      responses.delete(id);
      return Promise.resolve(value);
    }
    return new Promise((resolve, reject) => {
      const timer = setTimeout(() => {
        waiting.delete(id);
        reject(new Error(`timeout waiting for in-process response ${id}`));
      }, timeoutMs);
      waiting.set(id, { resolve, reject, timer });
    });
  }
  return { input, output, state, waitForResponse };
}

async function extrasTests() {
  // ---- flags ---------------------------------------------------------------
  {
    const host = createInProcessHost();
    const extension = defineExtension({
      extensionId: "flags-ext",
      capabilities: ["tools"],
      flags: [
        { name: "verbose", description: "Verbose output", type: "boolean", default: true },
        { name: "mode", description: "Mode", type: "string", default: "fast" },
      ],
      tools: [{
        name: "flag_probe",
        description: "Probe flags",
        parameters: { type: "object", properties: {}, additionalProperties: false },
        async execute(_args, ctx) {
          const single = await ctx.getFlag("verbose");
          const mode = await ctx.getFlag("mode");
          const missing = await ctx.getFlag("missing");
          const all = await ctx.getAllFlags();
          return {
            content: [{ type: "text", text: JSON.stringify({ single, mode, missing: missing === undefined ? null : missing, all }) }],
            isError: false,
          };
        },
      }],
    });
    check("declarative flags register locally and advertise registry",
      extension.flags.get("verbose").default === true
      && extension.flags.get("mode").default === "fast"
      && extension.resolveCapabilities().includes("registry"));
    check("getFlag falls back to local default without a session",
      (await extension.getFlag("verbose")) === true);
    host.state.flagValues.set("verbose", false);
    const session = new ExtensionSession(extension, { input: host.input, output: host.output, callbackTimeoutMs: 2000 }).start();
    try {
      const flagObject = defineExtension({
        extensionId: "flags-object",
        flags: { alpha: { description: "Alpha", type: "string", default: "a" } },
      });
      check("declarative flags object is supported",
        flagObject.flags.get("alpha").default === "a" && flagObject.resolveCapabilities().includes("registry"));
      assert.throws(() => defineExtension({ flags: [{ name: "bad", type: "number", default: 1 }] }));
      checks.push("invalid flag type rejected");

      host.input.write(encodeFrame({
        version: PROTOCOL_V3,
        id: 1,
        capability: "tools",
        operation: "call",
        payload: JSON.stringify({ name: "flag_probe", arguments: {} }),
      }));
      const response = await host.waitForResponse(1);
      const result = JSON.parse(JSON.parse(response.payload).content[0].text);
      check("getFlag returns host value and falls back to local default",
        response.ok && result.single === false && result.mode === "fast" && result.missing === null
        && result.all.verbose === false && result.all.mode === "fast", result);
      checkEqual("flag registry payloads",
        host.state.registryRequests.filter((item) => item.kind === "flag").map((item) => item.definition),
        [
          { description: "Verbose output", type: "boolean", default: true },
          { description: "Mode", type: "string", default: "fast" },
        ]);
      check("flag getFlag callback shape",
        host.state.callbacks.some((item) => item.capability === "context" && item.operation === "flag"
          && JSON.parse(item.payload).name === "verbose"));
    } finally {
      session.stop();
    }
  }

  // ---- events --------------------------------------------------------------
  {
    const host = createInProcessHost();
    const seenEvents = [];
    const extension = defineExtension((api) => {
      api.events.on("demo.topic", (data, _ctx, meta) => {
        seenEvents.push({ value: data ? data.value : null, topic: meta.topic });
      });
      api.onTick((payload) => ({
        ok: true,
        seen: seenEvents.length,
        payloadEvents: Array.isArray(payload.events) ? payload.events.length : 0,
      }));
      api.registerTool({
        name: "emit_event",
        description: "Emit inter-extension event",
        parameters: { type: "object", properties: { value: { type: "string" } }, additionalProperties: false },
        async execute(args, ctx) {
          const ok = await ctx.events.emit("demo.topic", { value: args.value });
          return { content: [{ type: "text", text: JSON.stringify({ ok, seen: seenEvents.length }) }], isError: false };
        },
      });
    });
    check("events handlers auto-add events and runtime capabilities",
      extension.resolveCapabilities().includes("events") && extension.resolveCapabilities().includes("runtime"));
    const session = new ExtensionSession(extension, { input: host.input, output: host.output, callbackTimeoutMs: 2000 }).start();
    try {
      host.input.write(encodeFrame({ version: 1, id: 0, capability: "", operation: "hello", payload: "" }));
      const hello = await host.waitForResponse(0);
      const caps = JSON.parse(hello.payload);
      check("hello advertises events capability", caps.includes("events") && caps.includes("runtime"));
      check("connection does not poll events before ticks", host.state.pollRequests.length === 0);

      host.input.write(encodeFrame({
        version: PROTOCOL_V3,
        id: 1,
        capability: "tools",
        operation: "call",
        payload: JSON.stringify({ name: "emit_event", arguments: { value: "a" } }),
      }));
      const emitted = await host.waitForResponse(1);
      const emitResult = JSON.parse(JSON.parse(emitted.payload).content[0].text);
      check("events emit dispatches locally and calls host callback",
        emitted.ok && emitResult.ok === true && emitResult.seen === 1
        && seenEvents[0].value === "a" && seenEvents[0].topic === "demo.topic", emitResult);
      check("events emit host payload shape",
        host.state.callbacks.some((item) => item.capability === "events" && item.operation === "emit"
          && JSON.parse(item.payload).topic === "demo.topic"
          && JSON.parse(item.payload).data.value === "a"));

      host.state.emitFail = true;
      host.input.write(encodeFrame({
        version: PROTOCOL_V3,
        id: 2,
        capability: "tools",
        operation: "call",
        payload: JSON.stringify({ name: "emit_event", arguments: { value: "b" } }),
      }));
      const failedEmit = await host.waitForResponse(2);
      const failedResult = JSON.parse(JSON.parse(failedEmit.payload).content[0].text);
      check("events emit reports host failure while local handlers still fire",
        failedEmit.ok && failedResult.ok === false && failedResult.seen === 2, failedResult);
      host.state.emitFail = false;

      host.state.pollCursor = 7;
      host.state.pollEvents = [{ seq: 2, extension: "other", topic: "demo.topic", data: { value: "polled" } }];
      host.input.write(encodeFrame({
        version: PROTOCOL_V3,
        id: 3,
        capability: "runtime",
        operation: "tick",
        payload: JSON.stringify({
          nowMs: 5,
          intervalMs: 100,
          events: [{ seq: 1, extension: "other", topic: "demo.topic", data: { value: "ticked" } }],
        }),
      }));
      const tick = await host.waitForResponse(3);
      const tickResult = JSON.parse(tick.payload);
      check("runtime tick dispatches payload and polled events before tick handlers",
        tick.ok && tickResult.ok === true && tickResult.seen === 4 && tickResult.payloadEvents === 1, tickResult);
      checkEqual("events poll uses advanced cursor", host.state.pollRequests[0], { after: 1 });
      checkEqual("events poll advances stored cursor", session.eventCursor, 7);
      check("payload tick event dispatched locally",
        seenEvents[2].value === "ticked" && seenEvents[3].value === "polled");

      host.state.pollEvents = [];
      host.input.write(encodeFrame({
        version: PROTOCOL_V3,
        id: 4,
        capability: "runtime",
        operation: "tick",
        payload: JSON.stringify({ nowMs: 6, intervalMs: 100 }),
      }));
      await host.waitForResponse(4);
      checkEqual("second events poll uses stored cursor", host.state.pollRequests[1], { after: 7 });
    } finally {
      session.stop();
    }

    const tickOnlyHost = createInProcessHost();
    const tickOnlySeen = [];
    const tickOnlyExtension = defineExtension((api) => {
      api.events.on("only.topic", (data) => tickOnlySeen.push(data.value));
      api.registerTool({ name: "noop", description: "Noop", execute: () => "ok" });
    });
    const tickOnlySession = new ExtensionSession(tickOnlyExtension, {
      input: tickOnlyHost.input,
      output: tickOnlyHost.output,
      callbackTimeoutMs: 2000,
    }).start();
    try {
      tickOnlyHost.input.write(encodeFrame({
        version: PROTOCOL_V3,
        id: 1,
        capability: "runtime",
        operation: "tick",
        payload: JSON.stringify({ nowMs: 1, intervalMs: 100, events: [{ topic: "only.topic", data: { value: "x" } }] }),
      }));
      const tickOnlyResponse = await tickOnlyHost.waitForResponse(1);
      check("tick dispatch runs without user tick handlers when events exist",
        tickOnlyResponse.ok && JSON.parse(tickOnlyResponse.payload).ok === true && tickOnlySeen[0] === "x");
    } finally {
      tickOnlySession.stop();
    }
  }

  // ---- markdown, entry/message renderers, component/canvas -----------------
  {
    const host = createInProcessHost();
    const rendererCalls = [];
    const extension = defineExtension((api) => {
      api.registerMarkdownTransformer((text, _ctx, _payload) => `**${text}**`, { name: "md" });
      api.registerMarkdownTransformer((text) => text.toUpperCase());
      api.registerMarkdownTransformer(() => 42, { name: "bad" });
      api.registerMarkdownTransformer(() => "z".repeat(70000), { name: "big" });
      api.registerEntryRenderer("summary", (payload, _ctx, meta) => {
        rendererCalls.push({ payload, meta });
        return { text: `rendered:${payload.title}:${payload.text}` };
      });
      api.registerEntryRenderer("same", () => ({
        version: 1, kind: "notification", id: "entry-doc", title: "Entry", text: "same", children: [],
      }));
      api.registerMessageRenderer("same", {
        version: 1, kind: "notification", id: "msg-doc", title: "Message", text: "same", children: [],
      });
      api.registerComponent("panel", () => ({
        version: 1, kind: "component", id: "panel-doc", title: "Panel", text: "panel", children: [],
      }));
      api.registerTool({
        name: "ui_helpers",
        description: "UI helpers",
        parameters: { type: "object", properties: {}, additionalProperties: false },
        execute(_args, ctx) {
          const canvas = ctx.ui.canvas(["row1", "row2"], { id: "cv", theme: ["accent"] });
          const component = ctx.ui.component({ id: "c1", title: "Comp", text: "hello", children: [canvas] });
          const componentFn = ctx.ui.component(() => ({ text: "fn-comp" }));
          ctx.ui.setWidget("card", component);
          ctx.ui.setHeader(componentFn);
          ctx.ui.setFooter({ kind: "component", id: "foot", text: "footer", children: [] });
          return {
            content: [{ type: "text", text: JSON.stringify({ canvas, component, componentFn }) }],
            isError: false,
          };
        },
      });
    });
    const session = new ExtensionSession(extension, { input: host.input, output: host.output, callbackTimeoutMs: 2000 }).start();
    try {
      host.input.write(encodeFrame({
        version: PROTOCOL_V3, id: 1, capability: "ui", operation: "transform",
        payload: JSON.stringify({ target: "markdown", name: "md", text: "hello" }),
      }));
      const mdResponse = await host.waitForResponse(1);
      checkEqual("markdown transformer callback returns text", JSON.parse(mdResponse.payload), { text: "**hello**" });

      host.input.write(encodeFrame({
        version: PROTOCOL_V3, id: 2, capability: "ui", operation: "transform",
        payload: JSON.stringify({ text: "abc" }),
      }));
      const defaultMd = await host.waitForResponse(2);
      checkEqual("default markdown transformer name", JSON.parse(defaultMd.payload), { text: "ABC" });

      host.input.write(encodeFrame({
        version: PROTOCOL_V3, id: 3, capability: "ui", operation: "transform",
        payload: JSON.stringify({ target: "markdown", name: "nope", text: "x" }),
      }));
      const unknownMd = await host.waitForResponse(3);
      check("unknown markdown transformer errors", !unknownMd.ok && unknownMd.error.includes("unknown markdown transformer"));

      host.input.write(encodeFrame({
        version: PROTOCOL_V3, id: 4, capability: "ui", operation: "transform",
        payload: JSON.stringify({ target: "markdown", name: "bad", text: "x" }),
      }));
      const badMd = await host.waitForResponse(4);
      check("non-string markdown result errors", !badMd.ok && badMd.error.includes("must return a string"));

      host.input.write(encodeFrame({
        version: PROTOCOL_V3, id: 5, capability: "ui", operation: "transform",
        payload: JSON.stringify({ target: "markdown", name: "big", text: "x" }),
      }));
      const bigMd = await host.waitForResponse(5);
      const bigText = JSON.parse(bigMd.payload).text;
      check("markdown transform output bounded to 64 KiB",
        bigMd.ok && Buffer.byteLength(bigText, "utf8") <= 65536 && bigText.length > 0);

      host.input.write(encodeFrame({
        version: PROTOCOL_V3, id: 6, capability: "ui", operation: "render",
        payload: JSON.stringify({ target: "entry", name: "summary", title: "T", kind: "status", text: "body" }),
      }));
      const entryRender = await host.waitForResponse(6);
      const entryDoc = JSON.parse(entryRender.payload);
      check("entry renderer receives payload and wraps text result",
        entryRender.ok && entryDoc.kind === "notification" && entryDoc.title === "T"
        && entryDoc.text === "rendered:T:body" && entryDoc.id === "doc1"
        && rendererCalls.length === 1
        && rendererCalls[0].payload.target === "entry"
        && rendererCalls[0].payload.name === "summary"
        && rendererCalls[0].payload.title === "T"
        && rendererCalls[0].payload.kind === "status"
        && rendererCalls[0].payload.text === "body"
        && rendererCalls[0].meta.kind === "notification", entryDoc);

      host.input.write(encodeFrame({
        version: PROTOCOL_V3, id: 7, capability: "ui", operation: "render",
        payload: JSON.stringify({ target: "message", name: "same", kind: "notification" }),
      }));
      const messageRender = await host.waitForResponse(7);
      check("message renderer static document matches target and name",
        messageRender.ok && JSON.parse(messageRender.payload).id === "msg-doc");

      host.input.write(encodeFrame({
        version: PROTOCOL_V3, id: 8, capability: "ui", operation: "render",
        payload: JSON.stringify({ target: "entry", name: "same", kind: "notification" }),
      }));
      const entrySame = await host.waitForResponse(8);
      check("entry renderer matching does not cross message names",
        entrySame.ok && JSON.parse(entrySame.payload).id === "entry-doc");

      host.input.write(encodeFrame({
        version: PROTOCOL_V3, id: 9, capability: "ui", operation: "render",
        payload: JSON.stringify({ target: "component", name: "panel" }),
      }));
      const componentRender = await host.waitForResponse(9);
      const componentDoc = JSON.parse(componentRender.payload);
      check("component renderer returns component document",
        componentRender.ok && componentDoc.kind === "component" && componentDoc.id === "panel-doc");

      host.input.write(encodeFrame({
        version: PROTOCOL_V3, id: 10, capability: "tools", operation: "call",
        payload: JSON.stringify({ name: "ui_helpers", arguments: {} }),
      }));
      const helpers = await host.waitForResponse(10);
      const helperResult = JSON.parse(JSON.parse(helpers.payload).content[0].text);
      checkEqual("ui.canvas helper shape",
        helperResult.canvas,
        { id: "cv", theme: ["accent"], kind: "canvas", text: "row1\nrow2" });
      check("ui.component helper normalizes component documents",
        helperResult.component.kind === "component"
        && helperResult.component.version === 1
        && helperResult.component.id === "c1"
        && helperResult.component.children[0].kind === "canvas"
        && helperResult.componentFn.kind === "component"
        && helperResult.componentFn.id === "comp1"
        && helperResult.componentFn.text === "fn-comp", helperResult);
      check("renderer helpers queue host descriptor registrations",
        host.state.registryRequests.some((item) => item.kind === "renderer" && item.name === "md"
          && item.definition.target === "markdown" && item.definition.operation === "transform")
        && host.state.registryRequests.some((item) => item.kind === "renderer" && item.name === "summary"
          && item.definition.target === "entry" && item.definition.operation === "render"));
      const uiPush = host.state.notifications
        .filter((item) => item.topic === "ui.setWidget" || item.topic === "ui.setHeader" || item.topic === "ui.setFooter")
        .map((item) => ({ topic: item.topic, payload: JSON.parse(item.payload) }));
      check("ui.setWidget/setHeader/setFooter accept component documents",
        uiPush.some((item) => item.topic === "ui.setWidget" && item.payload.widgetKey === "card"
          && item.payload.document.kind === "component" && item.payload.document.children[0].kind === "canvas")
        && uiPush.some((item) => item.topic === "ui.setHeader" && item.payload.document.kind === "component")
        && uiPush.some((item) => item.topic === "ui.setFooter" && item.payload.document.kind === "component"
          && item.payload.document.text === "footer"), uiPush);
    } finally {
      session.stop();
    }
  }

  // ---- renderer prefetch descriptors --------------------------------------
  {
    const host = createInProcessHost();
    const extension = defineExtension({
      extensionId: "prefetch-ext",
      capabilities: ["ui"],
    });
    extension.registerRenderer({
      target: "entry",
      name: "note",
      document: {
        version: 1,
        kind: "notification",
        id: "note-doc",
        title: "Note",
        text: "note body",
        children: [{ kind: "text", id: "note-line", text: "hello" }],
      },
    });
    extension.registerRenderer({
      kind: "message",
      name: "card",
      doc: {
        version: 1,
        kind: "notification",
        id: "card-doc",
        title: "Card",
        text: "card body",
        children: [],
      },
    });
    const session = new ExtensionSession(extension, { input: host.input, output: host.output, callbackTimeoutMs: 2000 }).start();
    try {
      host.input.write(encodeFrame({
        version: PROTOCOL_V3, id: 1, capability: "ui", operation: "render",
        payload: JSON.stringify({ kind: "renderer" }),
      }));
      const prefetch = await host.waitForResponse(1);
      const prefetchDoc = JSON.parse(prefetch.payload);
      check("ui/render prefetch returns first registered static renderer descriptor",
        prefetch.ok && prefetchDoc.kind === "renderer" && prefetchDoc.id === "note-doc"
        && prefetchDoc.title === "Note" && prefetchDoc.text === "note body"
        && prefetchDoc.renderer.target === "entry" && prefetchDoc.renderer.name === "note"
        && prefetchDoc.renderer.extension === "prefetch-ext"
        && prefetchDoc.renderer.capability === "ui" && prefetchDoc.renderer.operation === "render"
        && prefetchDoc.children.length === 1 && prefetchDoc.children[0].text === "hello", prefetchDoc);

      host.input.write(encodeFrame({
        version: PROTOCOL_V3, id: 2, capability: "ui", operation: "render",
        payload: JSON.stringify({
          kind: "renderer",
          context: JSON.stringify({ target: "message", name: "card" }),
        }),
      }));
      const hinted = await host.waitForResponse(2);
      const hintedDoc = JSON.parse(hinted.payload);
      check("ui/render prefetch honors context row hints and doc key",
        hinted.ok && hintedDoc.kind === "renderer" && hintedDoc.id === "card-doc"
        && hintedDoc.renderer.target === "message" && hintedDoc.renderer.name === "card", hintedDoc);

      host.input.write(encodeFrame({
        version: PROTOCOL_V3, id: 3, capability: "ui", operation: "render",
        payload: JSON.stringify({ kind: "renderer", context: "", target: "message", name: "card" }),
      }));
      const topLevelHinted = await host.waitForResponse(3);
      const topLevelDoc = JSON.parse(topLevelHinted.payload);
      check("ui/render prefetch honors top-level host target/name hints",
        topLevelHinted.ok && topLevelDoc.kind === "renderer" && topLevelDoc.id === "card-doc"
        && topLevelDoc.text === "card body"
        && topLevelDoc.renderer.target === "message" && topLevelDoc.renderer.name === "card"
        && topLevelDoc.renderer.extension === "prefetch-ext", topLevelDoc);

      host.input.write(encodeFrame({
        version: PROTOCOL_V3, id: 4, capability: "ui", operation: "render",
        payload: JSON.stringify({ kind: "notification", target: "message", name: "card" }),
      }));
      const nonRenderer = await host.waitForResponse(4);
      const nonRendererDoc = JSON.parse(nonRenderer.payload);
      check("non-renderer target/name requests preserve raw static document routing",
        nonRenderer.ok && nonRendererDoc.kind === "notification" && nonRendererDoc.id === "card-doc",
        nonRendererDoc);
    } finally {
      session.stop();
    }
  }

  {
    const host = createInProcessHost();
    const extension = defineExtension({
      extensionId: "prefetch-helper-ext",
      capabilities: ["ui"],
    });
    extension.registerEntryRenderer("summary_doc", {
      version: 1, kind: "notification", id: "summary-doc", title: "Summary", text: "summary body", children: [],
    });
    extension.registerMessageRenderer("msg_doc", {
      version: 1, kind: "notification", id: "msg-doc", title: "Message", text: "message body", children: [],
    });
    extension.registerComponent("panel_doc", {
      version: 1, kind: "component", id: "panel-doc", title: "Panel", text: "panel body", children: [],
    });
    extension.registerMarkdownTransformer((text) => text.toUpperCase(), { name: "md" });
    const session = new ExtensionSession(extension, { input: host.input, output: host.output, callbackTimeoutMs: 2000 }).start();
    try {
      const sendPrefetch = (id, payload = { kind: "renderer" }) => host.input.write(encodeFrame({
        version: PROTOCOL_V3, id, capability: "ui", operation: "render",
        payload: JSON.stringify(payload),
      }));
      sendPrefetch(1);
      const entryPrefetch = JSON.parse((await host.waitForResponse(1)).payload);
      check("ui/render prefetch returns static entry helper descriptor",
        entryPrefetch.kind === "renderer" && entryPrefetch.id === "summary-doc"
        && entryPrefetch.renderer.target === "entry" && entryPrefetch.renderer.name === "summary_doc"
        && entryPrefetch.renderer.extension === "prefetch-helper-ext", entryPrefetch);

      sendPrefetch(2, { kind: "renderer", context: JSON.stringify({ target: "message", name: "msg_doc" }) });
      const messagePrefetch = JSON.parse((await host.waitForResponse(2)).payload);
      check("ui/render prefetch matches static message helper via context",
        messagePrefetch.kind === "renderer" && messagePrefetch.id === "msg-doc"
        && messagePrefetch.renderer.target === "message" && messagePrefetch.renderer.name === "msg_doc", messagePrefetch);

      sendPrefetch(3, { kind: "renderer", context: JSON.stringify({ target: "component", name: "panel_doc" }) });
      const componentPrefetch = JSON.parse((await host.waitForResponse(3)).payload);
      check("ui/render prefetch matches static component helper via context",
        componentPrefetch.kind === "renderer" && componentPrefetch.id === "panel-doc"
        && componentPrefetch.renderer.target === "component" && componentPrefetch.renderer.name === "panel_doc",
        componentPrefetch);

      sendPrefetch(4, { kind: "renderer", context: JSON.stringify({ target: "markdown", name: "md" }) });
      const markdownPrefetch = JSON.parse((await host.waitForResponse(4)).payload);
      check("ui/render prefetch returns markdown transformer descriptor",
        markdownPrefetch.kind === "renderer" && markdownPrefetch.id === "rend1"
        && markdownPrefetch.renderer.target === "markdown" && markdownPrefetch.renderer.name === "md"
        && markdownPrefetch.renderer.operation === "transform", markdownPrefetch);

      sendPrefetch(5, { kind: "renderer", context: "", target: "message", name: "msg_doc" });
      const topLevelMessage = JSON.parse((await host.waitForResponse(5)).payload);
      check("ui/render prefetch matches helper via top-level host hints",
        topLevelMessage.kind === "renderer" && topLevelMessage.id === "msg-doc"
        && topLevelMessage.renderer.target === "message" && topLevelMessage.renderer.name === "msg_doc"
        && topLevelMessage.renderer.extension === "prefetch-helper-ext", topLevelMessage);

      sendPrefetch(6, { kind: "renderer", context: "", target: "markdown", name: "md" });
      const topLevelMarkdown = JSON.parse((await host.waitForResponse(6)).payload);
      check("ui/render prefetch marks markdown descriptor with top-level host hints",
        topLevelMarkdown.kind === "renderer" && topLevelMarkdown.id === "rend1"
        && topLevelMarkdown.renderer.target === "markdown" && topLevelMarkdown.renderer.name === "md"
        && topLevelMarkdown.renderer.operation === "transform", topLevelMarkdown);
    } finally {
      session.stop();
    }
  }

  // ---- pending namespaces --------------------------------------------------
  {
    const host = createInProcessHost();
    const extension = defineExtension({
      extensionId: "pending-ext",
      capabilities: ["tools", "registry"],
      pendingNamespaces: [{
        name: "auto.ns",
        description: "Auto namespace",
        ready: () => [{
          name: "auto_tool",
          description: "Auto tool",
          parameters: { type: "object", properties: {}, additionalProperties: false },
          execute: () => "auto",
        }],
      }],
      tools: [{
        name: "start_pending",
        description: "Start pending namespaces",
        parameters: { type: "object", properties: { mode: { type: "string" } }, additionalProperties: false },
        async execute(args, ctx) {
          if (args.mode === "reject") {
            const outcome = await ctx.registerPendingNamespace("bad.ns", async () => {
              throw new Error("pending boom");
            });
            return { content: [{ type: "text", text: JSON.stringify({ outcome, pending: ctx.getPendingNamespaces() }) }], isError: false };
          }
          const outcome = await ctx.registerPendingNamespace(
            { name: "late.ns", description: "Late namespace" },
            async () => [{
              name: "late_tool",
              description: "Late tool",
              parameters: { type: "object", properties: {}, additionalProperties: false },
              execute: () => "late",
            }],
          );
          return { content: [{ type: "text", text: JSON.stringify({ outcome, pending: ctx.getPendingNamespaces() }) }], isError: false };
        },
      }],
    });
    assert.throws(() => extension.registerPendingNamespace("bad name", []));
    checks.push("invalid pending namespace name rejected");
    const session = new ExtensionSession(extension, { input: host.input, output: host.output, callbackTimeoutMs: 2000 }).start();
    try {
      host.input.write(encodeFrame({ version: PROTOCOL_V3, id: 1, capability: "tools", operation: "list", payload: "{}" }));
      const listed = await host.waitForResponse(1);
      const names = JSON.parse(listed.payload).map((item) => item.name);
      check("declarative pending namespace registers tools before dispatch",
        listed.ok && names.includes("auto_tool") && names.includes("start_pending"), names);
      const autoRegIndex = host.state.registryRequests.findIndex((item) => item.kind === "pending_namespace" && item.name === "auto.ns");
      const autoToolIndex = host.state.registryRequests.findIndex((item) => item.kind === "tool" && item.name === "auto_tool");
      check("pending namespace registers before tool and unregisters after",
        autoRegIndex >= 0 && autoToolIndex > autoRegIndex
        && host.state.unregisterRequests.some((item) => item.kind === "pending_namespace" && item.name === "auto.ns")
        && host.state.registryRequests[autoRegIndex].definition.description === "Auto namespace");

      host.input.write(encodeFrame({
        version: PROTOCOL_V3, id: 2, capability: "tools", operation: "call",
        payload: JSON.stringify({ name: "start_pending", arguments: {} }),
      }));
      const started = await host.waitForResponse(2);
      const startResult = JSON.parse(JSON.parse(started.payload).content[0].text);
      check("registerPendingNamespace resolves tools and unregisters pending entry",
        startResult.outcome.status === "settled"
        && startResult.outcome.registered.includes("late_tool")
        && startResult.outcome.error === null
        && startResult.pending["late.ns"].status === "settled"
        && startResult.pending["auto.ns"].status === "settled"
        && host.state.registryRequests.some((item) => item.kind === "pending_namespace" && item.name === "late.ns")
        && host.state.registryRequests.some((item) => item.kind === "tool" && item.name === "late_tool")
        && host.state.unregisterRequests.some((item) => item.kind === "pending_namespace" && item.name === "late.ns")
        , startResult);

      host.input.write(encodeFrame({
        version: PROTOCOL_V3, id: 3, capability: "tools", operation: "call",
        payload: JSON.stringify({ name: "start_pending", arguments: { mode: "reject" } }),
      }));
      const rejected = await host.waitForResponse(3);
      const rejectResult = JSON.parse(JSON.parse(rejected.payload).content[0].text);
      check("rejected pending namespace unregisters without unhandled rejection",
        rejected.ok
        && rejectResult.outcome.status === "rejected"
        && rejectResult.outcome.registered.length === 0
        && rejectResult.outcome.error.includes("pending boom")
        && host.state.unregisterRequests.some((item) => item.kind === "pending_namespace" && item.name === "bad.ns")
        , rejectResult);
      checkEqual("getPendingNamespaces exposes local status map",
        extension.getPendingNamespaces()["auto.ns"].status, "settled");
    } finally {
      session.stop();
    }
    const pendingObjectExtension = defineExtension({
      extensionId: "pending-object",
      pendingNamespaces: { "obj.ns": { description: "Obj namespace", ready: () => [] } },
    });
    check("declarative pendingNamespaces object is supported",
      pendingObjectExtension.getPendingNamespaces()["obj.ns"].description === "Obj namespace"
      && pendingObjectExtension.getPendingNamespaces()["obj.ns"].status === "pending");
  }
}

async function apiCoverageTests() {
  const host = createInProcessHost();
  const seen = [];
  const extension = defineExtension((api) => {
    api.on("input", () => ({ action: "allow", tag: "first" }));
    api.on("input", () => ({ action: "allow", tag: "second" }));
    api.registerCommand({ name: "dup", description: "first", handler: () => "one" });
    api.registerCommand({ name: "dup", description: "second", handler: () => "two" });
    api.registerCommand({
      name: "comp",
      description: "completions",
      async getArgumentCompletions(prefix) {
        return ["hello", "help"].filter((item) => item.startsWith(prefix));
      },
    });
  });
  const firstHandler = extension.hooks.get("input")[0];
  const secondHandler = extension.hooks.get("input")[1];
  const off = extension.on("input", (data) => seen.push(data));
  check(
    "on returns callable unsubscribe with extension chaining",
    typeof off === "function" && typeof off.registerTool === "function" && off.__harnessExtension === true,
  );
  off();
  check(
    "unsubscribe removes only its own registration",
    extension.hooks.get("input").length === 2
      && extension.hooks.get("input")[0] === firstHandler
      && extension.hooks.get("input")[1] === secondHandler,
  );
  const defined = defineTool({
    name: "dt",
    inputSchema: { type: "object", properties: {} },
    label: "DT",
    idempotent: true,
  });
  check(
    "defineTool normalizes schema aliases and metadata",
    defined.name === "dt" && defined.parameters.type === "object" && defined.label === "DT" && defined.idempotent === true,
  );
  check(
    "duplicate commands preserved in commandList and map latest",
    extension.commandList.length === 3
      && extension.commands.get("dup").description === "second"
      && extension.getCommands().filter((item) => item.name === "dup").length === 2,
  );

  host.state.callbackResponses.set("session/getSessionName", { sessionName: "demo" });
  host.state.callbackResponses.set("tools/getActiveTools", [{ name: "active_one" }]);
  host.state.callbackResponses.set("tools/listTools", [{ name: "active_one" }, { name: "other_one" }]);
  host.state.callbackResponses.set("model/getThinkingLevel", { thinking: "high", level: "high" });
  host.state.callbackResponses.set("context/process.exec", (payload) => ({
    stdout: `out:${payload.args.join(",")}`,
    stderr: "",
    code: 0,
    killed: false,
    truncated: false,
  }));
  host.state.callbackResponses.set("action/settings.get", { theme: "dark", max: 4 });
  host.state.callbackResponses.set("action/model.set", (payload) => (payload.wait_ms
    ? { status: "ok", id: 2, result: true }
    : { status: "queued", id: 2 }));
  host.state.callbackResponses.set("action/thinking.set", (payload) => (payload.wait_ms
    ? { status: "ok", id: 3, result: true }
    : { status: "queued", id: 3 }));
  host.state.callbackResponses.set("mcp/getMcpServers", [{ name: "host_srv" }]);
  host.state.callbackResponses.set("providers/unregister", (payload) => ({
    status: "unregistered",
    kind: "provider",
    name: payload.name,
  }));

  const session = new ExtensionSession(extension, {
    input: host.input,
    output: host.output,
    callbackTimeoutMs: 2000,
  }).start();
  try {
    const sent = await extension.sendMessage("hello", {
      deliverAs: "steer",
      triggerTurn: true,
      display: false,
      customType: "note",
      details: { a: 1 },
    });
    check("sendMessage queues session.message", sent.status === "queued" && sent.id === 1);
    const messageRequest = host.state.requests.find(
      (item) => item.kind === "callback" && item.capability === "action" && item.operation === "session.message",
    );
    const messagePayload = messageRequest ? JSON.parse(messageRequest.payload) : {};
    check(
      "sendMessage payload shape",
      messagePayload.content === "hello"
        && messagePayload.deliverAs === "steer"
        && messagePayload.triggerTurn === true
        && messagePayload.display === false
        && messagePayload.customType === "note"
        && messagePayload.details.a === 1,
    );
    await extension.sendUserMessage("prompt", { deliverAs: "followUp" });
    const userMessageRequest = host.state.requests.filter(
      (item) => item.kind === "callback" && item.capability === "action" && item.operation === "session.message",
    ).pop();
    const userMessagePayload = JSON.parse(userMessageRequest.payload);
    check(
      "sendUserMessage expands prompt templates by default",
      userMessagePayload.content === "prompt"
        && userMessagePayload.deliverAs === "followUp"
        && userMessagePayload.expandPromptTemplates === false,
    );
    await extension.appendEntry("custom_type", { a: 1 });
    const appendEntryRequest = host.state.requests.find(
      (item) => item.kind === "callback" && item.capability === "action" && item.operation === "session.appendEntry",
    );
    check(
      "appendEntry payload uses type/data",
      appendEntryRequest
        && JSON.parse(appendEntryRequest.payload).type === "custom_type"
        && JSON.parse(appendEntryRequest.payload).data.a === 1,
    );
    await extension.appendUsage({ input: 3, output: 5 });
    check(
      "appendUsage queues usage record",
      host.state.requests.some((item) => item.kind === "callback" && item.capability === "action"
        && item.operation === "session.appendUsage" && JSON.parse(item.payload).input === 3),
    );
    await extension.setSessionName("renamed");
    check(
      "setSessionName queues session.setName",
      host.state.requests.some((item) => item.kind === "callback" && item.capability === "action"
        && item.operation === "session.setName" && JSON.parse(item.payload).name === "renamed"),
    );
    check("getSessionName reads host callback", (await extension.getSessionName()) === "demo");
    await extension.setLabel("e1", "label1");
    check(
      "setLabel queues session.label",
      host.state.requests.some((item) => item.kind === "callback" && item.capability === "action"
        && item.operation === "session.label" && JSON.parse(item.payload).entry === "e1"
        && JSON.parse(item.payload).label === "label1"),
    );
    check("setModel waits and returns bool", (await extension.setModel({ provider: "p", model: "m" }, { waitMs: 100 })) === true);
    const modelRequest = host.state.requests.find(
      (item) => item.kind === "callback" && item.capability === "action" && item.operation === "model.set",
    );
    check(
      "setModel payload includes provider/model/wait_ms",
      modelRequest
        && JSON.parse(modelRequest.payload).provider === "p"
        && JSON.parse(modelRequest.payload).model === "m"
        && JSON.parse(modelRequest.payload).wait_ms === 100,
    );
    check("setThinkingLevel returns bool", (await extension.setThinkingLevel("high", { wait_ms: 50 })) === true);
    check("getThinkingLevel reads host callback", (await extension.getThinkingLevel()) === "high");
    const activeTools = await extension.getActiveTools();
    const allTools = await extension.getAllTools();
    check(
      "getActiveTools/getAllTools read host callbacks",
      activeTools[0].name === "active_one" && allTools.length === 2,
    );
    await extension.setActiveTools(["active_one"], ["other_one"]);
    const activeRequest = host.state.requests.find(
      (item) => item.kind === "callback" && item.capability === "action" && item.operation === "tools.setActive",
    );
    check(
      "setActiveTools payload includes active/inactive",
      activeRequest
        && JSON.parse(activeRequest.payload).active[0] === "active_one"
        && JSON.parse(activeRequest.payload).inactive[0] === "other_one",
    );
    const execResult = await extension.exec("echo", ["a", "b"], {
      timeout: 100,
      cwd: "/tmp/ws",
      maxBuffer: 2048,
    });
    check(
      "exec returns host process result",
      execResult.stdout === "out:a,b"
        && execResult.stderr === ""
        && execResult.code === 0
        && execResult.killed === false
        && execResult.truncated === false,
    );
    const execRequest = host.state.requests.find(
      (item) => item.kind === "callback" && item.capability === "context" && item.operation === "process.exec",
    );
    const execPayload = JSON.parse(execRequest.payload);
    check(
      "exec payload includes timeout/cwd/max_buffer",
      execPayload.timeout_ms === 100 && execPayload.max_buffer === 2048 && execPayload.cwd === "/tmp/ws",
    );
    const settings = await extension.getSettings();
    check("getSettings reads host action", settings.theme === "dark" && settings.max === 4);
    await extension.reload();
    check(
      "reload queues session.reload",
      host.state.requests.some((item) => item.kind === "callback" && item.capability === "action"
        && item.operation === "session.reload"),
    );

    extension.registerProvider("p1", {
      baseUrl: "http://127.0.0.1:1/v1",
      api: "openai-completions",
      models: [{ id: "m1", name: "M1" }],
    });
    extension.registerVirtualModel({ id: "vm1", name: "VM1", provider: "p1" });
    check(
      "registerVirtualModel merges into provider models",
      extension.providers.get("p1").models.some((item) => item.id === "vm1" && item.type === "virtual"),
    );
    check(
      "unregisterVirtualModel removes virtual model",
      extension.unregisterVirtualModel("vm1") === true
        && !extension.providers.get("p1").models.some((item) => item.id === "vm1"),
    );
    check(
      "unregisterProvider calls host providers unregister",
      (await extension.unregisterProvider("p1")) === true && !extension.providers.has("p1"),
    );

    extension.registerMcpServer({
      name: "dyn_srv",
      transport: "http",
      url: "http://127.0.0.1:9/mcp",
      timeoutMs: 500,
    });
    check(
      "registerMcpServer emits mcp.register notification",
      host.state.notifications.some((item) => item.topic === "mcp.register"
        && JSON.parse(item.payload).name === "dyn_srv"
        && JSON.parse(item.payload).timeout_ms === 500),
    );
    const mcpServers = await extension.getMcpServers();
    check("getMcpServers reads host callback", Array.isArray(mcpServers) && mcpServers[0].name === "host_srv");
    check(
      "unregisterMcpServer removes local server and emits notification",
      extension.unregisterMcpServer("dyn_srv") === true
        && host.state.notifications.some((item) => item.topic === "mcp.unregister"
          && JSON.parse(item.payload).name === "dyn_srv")
        && !extension.mcpServers.some((item) => item.name === "dyn_srv"),
    );

    host.input.write(encodeFrame({
      version: PROTOCOL_V3,
      id: 1,
      capability: "commands",
      operation: "list",
      payload: "{}",
    }));
    const listResponse = await host.waitForResponse(1);
    const listedCommands = JSON.parse(listResponse.payload);
    check(
      "commands/list preserves duplicate command names",
      listedCommands.filter((item) => item.name === "dup").length === 2,
    );
    host.input.write(encodeFrame({
      version: PROTOCOL_V3,
      id: 2,
      capability: "commands",
      operation: "argument_completions",
      payload: JSON.stringify({ name: "comp", arguments: "he" }),
    }));
    const completionResponse = await host.waitForResponse(2);
    checkEqual("commands argument completions", JSON.parse(completionResponse.payload).items, ["hello", "help"]);
    host.input.write(encodeFrame({
      version: PROTOCOL_V3,
      id: 3,
      capability: "commands",
      operation: "call",
      payload: JSON.stringify({ name: "dup", arguments: "" }),
    }));
    const duplicateResponse = await host.waitForResponse(3);
    check("duplicate command call routes latest", JSON.parse(duplicateResponse.payload).text === "two");
    host.input.write(encodeFrame({
      version: PROTOCOL_V3,
      id: 4,
      capability: "hooks",
      operation: "input",
      payload: JSON.stringify({ text: "x" }),
    }));
    const hookResponse = await host.waitForResponse(4);
    check(
      "unsubscribed handler does not run",
      JSON.parse(hookResponse.payload).tag === "second" && seen.length === 0,
    );
  } finally {
    session.stop();
  }
  check("context signal aborts when session stops", session.context.signal.aborted === true);
}

async function dispatchCoverageTests() {
  const previousKey = process.env.EXT_SDK_KEY;
  const previousHeader = process.env.EXT_SDK_HEADER;
  process.env.EXT_SDK_KEY = "env-key";
  process.env.EXT_SDK_HEADER = "header-env";
  const host = createInProcessHost();
  const extension = defineExtension((api) => {
    api.registerTool({
      name: "new_sig",
      description: "New signature tool",
      parameters: { type: "object", properties: { x: { type: "number" } }, additionalProperties: false },
      idempotent: true,
      annotations: {
        readOnlyHint: true,
        destructiveHint: false,
        idempotentHint: true,
        openWorldHint: false,
      },
      namespace: { name: "demo", aliases: ["d"], description: "Demo", instructions: "Use demo" },
      label: "New Sig",
      promptSnippet: "New signature tool",
      promptGuidelines: ["guideline one"],
      exposure: "direct",
      outputSchema: { type: "object", properties: { ok: { type: "boolean" } } },
      executionMode: "parallel",
      defaultActive: true,
      reachesTools: "all",
      constrainedSampling: { strict: true },
      async execute(toolCallId, params, signal, onUpdate, ctx) {
        await onUpdate({ text: "progress" });
        return {
          content: [{ type: "text", text: `new:${params.x}` }],
          structuredContent: {
            toolCallId,
            signalAborted: signal.aborted,
            hasContext: Boolean(ctx && ctx.ui),
          },
          details: { detail: "yes" },
          usage: { input: 1, output: 2 },
          terminate: true,
          isError: false,
        };
      },
    });
    api.registerTool({
      name: "legacy_sig",
      description: "Legacy signature tool",
      parameters: { type: "object", properties: {}, additionalProperties: false },
      execute(args, ctx, meta) {
        return {
          content: [{
            type: "text",
            text: JSON.stringify({
              args,
              metaName: meta.name,
              hasSignal: Boolean(meta.signal),
              hasOnUpdate: typeof meta.onUpdate === "function",
              hasCtx: Boolean(ctx && ctx.ui),
            }),
          }],
          isError: false,
        };
      },
    });
    api.registerTool({
      name: "prepare_tool",
      description: "Prepare hooks tool",
      parameters: { type: "object", properties: {}, additionalProperties: false },
      prepareArguments(args) {
        return { ...args, value: Number(args.value ?? 0) + 1, prepared: true };
      },
      prepareLoadout(loadout) {
        return { descriptions: { [loadout.tool ?? "prepare_tool"]: "desc" }, hiddenDeclarations: ["hidden"] };
      },
      reachesTools(input) {
        return input === "all" ? "all" : ["a", "b"];
      },
      directCallError(name) {
        return name === "blocked" ? "direct call blocked" : "";
      },
      execute: () => "ok",
    });
    api.registerProvider("p1", {
      baseUrl: "http://127.0.0.1:2/v1",
      api: "openai-completions",
      models: [{ id: "m1", name: "M1" }],
      apiKey: "${EXT_SDK_KEY}",
      headers: { "X-Test": "${EXT_SDK_HEADER}" },
      authHeader: true,
      async refreshModels() {
        return [{ id: "refreshed", name: "Refreshed" }];
      },
      oauth: {
        async login() {
          return { authUrl: "http://127.0.0.1/auth" };
        },
      },
      async streamSimple(model, context) {
        return `streamed:${model.id}:${context.messages[0]?.content ?? ""}`;
      },
    });
    api.registerProvider("p2", {
      baseUrl: "http://127.0.0.1:3/v1",
      api: "openai-completions",
      models: [{ id: "m2", name: "M2" }],
      apiKey: "!printf cmd-key",
    });
    api.registerVirtualModel({ id: "vm2", name: "VM2", provider: "p1" });
    api.registerMarkdownTransformer((text) => text.toUpperCase(), {
      name: "md2",
      messageTypes: ["assistant"],
    });
    api.registerToolRenderer((toolName, next) => {
      if (toolName !== "new_sig") return next();
      return {
        document: {
          version: 1,
          kind: "component",
          id: "tool-card",
          title: "",
          text: `rendered:${toolName}`,
          children: [],
        },
      };
    });
  });

  const entry = { id: "e1", parentId: "", role: "user", content: "hi", labels: ["L"] };
  host.state.callbackResponses.set("context/getContext", {
    cwd: "/tmp/ws",
    workspace: "/tmp/ws",
    extension: "ext-dispatch",
    permission_mode: "auto",
    project_trusted: true,
    mode: "auto",
    hasUI: true,
    provider: "prov",
    model: "m1",
    thinking: "high",
    scopedModelsJson: JSON.stringify([{ id: "m1" }]),
    isIdle: true,
    hasPendingMessages: false,
  });
  host.state.callbackResponses.set("context/isProjectTrusted", { projectTrusted: true });
  host.state.callbackResponses.set("context/process.exec", (payload) => ({
    stdout: `ctx-out:${payload.args.join(",")}`,
    stderr: "",
    code: 0,
    killed: false,
    truncated: false,
  }));
  host.state.callbackResponses.set("session/getCwd", { cwd: "/tmp/ws" });
  host.state.callbackResponses.set("session/getSessionDir", { sessionDir: "/tmp/ws/sessions" });
  host.state.callbackResponses.set("session/getSessionId", { sessionId: "sid-1" });
  host.state.callbackResponses.set("session/getSessionFile", { sessionFile: "/tmp/ws/session.jsonl" });
  host.state.callbackResponses.set("session/getSessionName", { sessionName: "demo" });
  host.state.callbackResponses.set("session/getHeader", { sessionName: "demo", sessionFile: "/tmp/ws/session.jsonl" });
  host.state.callbackResponses.set("session/getEntries", [entry]);
  host.state.callbackResponses.set("session/getEntry", (payload) => (payload.id === "e1" ? entry : null));
  host.state.callbackResponses.set("session/getBranch", [entry]);
  host.state.callbackResponses.set("session/getTree", { entries: [entry], leaf: "e1", labels: [], sessionName: "demo" });
  host.state.callbackResponses.set("session/getLeafId", { leafId: "e1", leaf: "e1" });
  host.state.callbackResponses.set("session/getLeafEntry", entry);
  host.state.callbackResponses.set("session/getLabel", { labels: [{ target: "e1", label: "L" }] });
  host.state.callbackResponses.set("session/buildContextEntries", { leaf: "e1", entries: [entry] });
  host.state.callbackResponses.set("session/buildSessionProjection", {
    sessionName: "demo",
    leaf: "e1",
    entries: [entry],
  });
  host.state.callbackResponses.set("session/isIdle", { isIdle: true });
  host.state.callbackResponses.set("session/hasPendingMessages", { hasPendingMessages: false });
  host.state.callbackResponses.set("session/getContextUsage", { tokens: 10 });
  host.state.callbackResponses.set("session/getSystemPrompt", { systemPrompt: "sys" });
  host.state.callbackResponses.set("session/getSystemPromptOptions", { options: true });
  host.state.callbackResponses.set("session/waitForIdle", { isIdle: true, waitedMs: 5 });
  host.state.callbackResponses.set("model/getModel", {
    provider: "prov",
    model: "m1",
    thinking: "high",
    mode: "auto",
  });
  host.state.callbackResponses.set("model/getProvider", { provider: "prov", model: "m1", configured: true });
  host.state.callbackResponses.set("model/getProviderAuth", { provider: "prov", methods: [], configured: true });
  host.state.callbackResponses.set("model/getThinkingLevel", { thinking: "high", level: "high" });
  host.state.callbackResponses.set("model/getScopedModels", [{ id: "m1" }]);
  host.state.callbackResponses.set("model/stream", { __error: "model streaming is not available through host callbacks" });
  host.state.callbackResponses.set("model/complete", { __error: "model streaming is not available through host callbacks" });
  host.state.callbackResponses.set("tools/listTools", [{ name: "host_tool" }, { name: "boom" }]);
  host.state.callbackResponses.set("tools/getActiveTools", [{ name: "host_tool" }]);
  host.state.callbackResponses.set("tools/execute", (payload) => {
    if (payload.tool === "boom") {
      return { content: "failed", isError: true, details: {}, nestedCalls: 0 };
    }
    return {
      content: `host:${JSON.stringify(payload.arguments)}`,
      isError: false,
      structuredContent: { ok: true },
      details: { d: 1 },
      usage: { tokens: 1 },
      nestedCalls: 0,
    };
  });
  host.state.callbackResponses.set("ui/select", { cancelled: false, value: "chosen" });
  host.state.callbackResponses.set("ui/confirm", { cancelled: false, confirmed: true });
  host.state.callbackResponses.set("ui/input", { cancelled: false, value: "in" });
  host.state.callbackResponses.set("ui/editor", { cancelled: false, value: "ed" });
  host.state.callbackResponses.set("ui/getEditorText", { text: "editor text" });
  host.state.callbackResponses.set("ui/getToolsExpanded", { expanded: true });
  host.state.callbackResponses.set("ui/setToolsExpanded", (payload) => ({ expanded: payload.expanded }));
  host.state.callbackResponses.set("ui/setWorkingMessage", {});
  host.state.callbackResponses.set("ui/setWorkingVisible", {});
  host.state.callbackResponses.set("ui/setWorkingIndicator", {});
  host.state.callbackResponses.set("ui/setHiddenThinkingLabel", {});
  host.state.callbackResponses.set("ui/getAllThemes", {
    themes: [{ name: "dark", appearance: "dark", colors: { accent: "#ff0000" } }],
  });
  host.state.callbackResponses.set("ui/getTheme", {
    name: "dark",
    appearance: "dark",
    colors: { accent: "#ff0000" },
  });
  host.state.callbackResponses.set("ui/setTheme", { success: true });
  host.state.callbackResponses.set("ui/getEditorComponent", {
    document: { version: 1, kind: "component", id: "ed", title: "", text: "ed", children: [] },
  });
  host.state.callbackResponses.set("ui/setEditorComponent", (payload) => ({ document: payload.document ?? null }));
  host.state.callbackResponses.set("ui/addAutocompleteProvider", (payload) => ({ id: payload.id }));
  host.state.callbackResponses.set("ui/custom", (payload) => ({
    action: "submit",
    value: payload.document?.text ?? "",
    cancelled: false,
  }));

  const session = new ExtensionSession(extension, {
    input: host.input,
    output: host.output,
    callbackTimeoutMs: 2000,
  }).start();
  try {
    host.input.write(encodeFrame({ version: PROTOCOL_V3, id: 1, capability: "tools", operation: "list", payload: "{}" }));
    const toolsResponse = await host.waitForResponse(1);
    const descriptors = JSON.parse(toolsResponse.payload);
    const newDescriptor = descriptors.find((item) => item.name === "new_sig");
    check(
      "tools/list emits full metadata descriptor",
      newDescriptor
        && newDescriptor.label === "New Sig"
        && newDescriptor.exposure === "direct"
        && newDescriptor.executionMode === "parallel"
        && newDescriptor.defaultActive === true
        && newDescriptor.reachesTools === "all"
        && newDescriptor.annotations.readOnlyHint === true
        && newDescriptor.annotations.destructiveHint === false
        && newDescriptor.namespace.name === "demo"
        && newDescriptor.promptGuidelines[0] === "guideline one"
        && newDescriptor.outputSchema.type === "object"
        && newDescriptor.constrainedSampling.strict === true,
    );

    host.input.write(encodeFrame({
      version: PROTOCOL_V3,
      id: 2,
      capability: "tools",
      operation: "call",
      payload: JSON.stringify({ name: "new_sig", arguments: { x: 4 }, toolCallId: "call-1" }),
    }));
    const newToolResponse = await host.waitForResponse(2);
    const newToolResult = JSON.parse(newToolResponse.payload);
    check(
      "tools/call new execute signature receives toolCallId/signal/onUpdate/ctx",
      newToolResponse.ok
        && newToolResult.content[0].text === "new:4"
        && newToolResult.structuredContent.toolCallId === "call-1"
        && newToolResult.structuredContent.signalAborted === false
        && newToolResult.structuredContent.hasContext === true
        && newToolResult.details.detail === "yes"
        && newToolResult.usage.output === 2
        && newToolResult.terminate === true,
    );
    check(
      "tools/call onUpdate sends tools/update callback",
      host.state.callbacks.some((item) => item.capability === "tools" && item.operation === "update"
        && JSON.parse(item.payload).tool === "new_sig"
        && JSON.parse(item.payload).result.content[0].text === "progress"),
    );

    host.input.write(encodeFrame({
      version: PROTOCOL_V3,
      id: 3,
      capability: "tools",
      operation: "call",
      payload: JSON.stringify({ name: "legacy_sig", arguments: { a: 1 } }),
    }));
    const legacyResponse = await host.waitForResponse(3);
    const legacyResult = JSON.parse(JSON.parse(legacyResponse.payload).content[0].text);
    check(
      "tools/call legacy execute signature receives meta helpers",
      legacyResult.args.a === 1
        && legacyResult.metaName === "legacy_sig"
        && legacyResult.hasSignal === true
        && legacyResult.hasOnUpdate === true
        && legacyResult.hasCtx === true,
    );

    host.input.write(encodeFrame({
      version: PROTOCOL_V3,
      id: 4,
      capability: "tools",
      operation: "prepare_arguments",
      payload: JSON.stringify({ tool: "prepare_tool", arguments: { value: 1 } }),
    }));
    const preparedResponse = await host.waitForResponse(4);
    checkEqual("tools/prepare_arguments", JSON.parse(preparedResponse.payload).arguments, { value: 2, prepared: true });

    host.input.write(encodeFrame({
      version: PROTOCOL_V3,
      id: 5,
      capability: "tools",
      operation: "prepare_loadout",
      payload: JSON.stringify({ tool: "prepare_tool", loadout: { tool: "prepare_tool" } }),
    }));
    const loadoutResponse = await host.waitForResponse(5);
    checkEqual("tools/prepare_loadout", JSON.parse(loadoutResponse.payload), {
      descriptions: { prepare_tool: "desc" },
      hiddenDeclarations: ["hidden"],
    });

    host.input.write(encodeFrame({
      version: PROTOCOL_V3,
      id: 6,
      capability: "tools",
      operation: "reaches_tools",
      payload: JSON.stringify({ tool: "prepare_tool", input: "x" }),
    }));
    const reachesResponse = await host.waitForResponse(6);
    checkEqual("tools/reaches_tools", JSON.parse(reachesResponse.payload), { reaches: ["a", "b"] });

    host.input.write(encodeFrame({
      version: PROTOCOL_V3,
      id: 7,
      capability: "tools",
      operation: "direct_call_error",
      payload: JSON.stringify({ tool: "prepare_tool", name: "blocked", loadout: {} }),
    }));
    const directErrorResponse = await host.waitForResponse(7);
    checkEqual("tools/direct_call_error", JSON.parse(directErrorResponse.payload), { error: "direct call blocked" });

    host.input.write(encodeFrame({
      version: PROTOCOL_V3,
      id: 8,
      capability: "tools",
      operation: "update",
      payload: JSON.stringify({ tool: "x", result: { text: "up" } }),
    }));
    const updateResponse = await host.waitForResponse(8);
    check("tools/update accepted", updateResponse.ok && JSON.parse(updateResponse.payload).ok === true);

    host.input.write(encodeFrame({
      version: PROTOCOL_V3,
      id: 9,
      capability: "providers",
      operation: "models",
      payload: "{}",
    }));
    const providersResponse = await host.waitForResponse(9);
    const providerDoc = JSON.parse(providersResponse.payload);
    check(
      "providers/models merges refreshModels and virtual models",
      providerDoc.providers.p1.models.some((item) => item.id === "refreshed")
        && providerDoc.providers.p1.models.some((item) => item.id === "vm2" && item.type === "virtual")
        && providerDoc.providers.p2.models[0].id === "m2",
    );

    host.input.write(encodeFrame({
      version: PROTOCOL_V3,
      id: 10,
      capability: "providers",
      operation: "auth",
      payload: JSON.stringify({ provider: "p1" }),
    }));
    const authResponse = await host.waitForResponse(10);
    const auth = JSON.parse(authResponse.payload);
    check(
      "providers/auth resolves interpolated apiKey and authHeader",
      auth.apiKey === "env-key"
        && auth.headers["X-Test"] === "header-env"
        && auth.headers.Authorization === "Bearer env-key"
        && auth.configured === true,
    );

    host.input.write(encodeFrame({
      version: PROTOCOL_V3,
      id: 11,
      capability: "providers",
      operation: "auth",
      payload: JSON.stringify({ provider: "p2" }),
    }));
    const commandAuthResponse = await host.waitForResponse(11);
    check("providers/auth runs !command apiKey", JSON.parse(commandAuthResponse.payload).apiKey === "cmd-key");

    host.input.write(encodeFrame({
      version: PROTOCOL_V3,
      id: 12,
      capability: "providers",
      operation: "login",
      payload: JSON.stringify({ provider: "p1" }),
    }));
    const loginResponse = await host.waitForResponse(12);
    check("providers/login calls oauth login", JSON.parse(loginResponse.payload).authUrl === "http://127.0.0.1/auth");

    host.input.write(encodeFrame({
      version: PROTOCOL_V3,
      id: 13,
      capability: "providers",
      operation: "stream",
      payload: JSON.stringify({ provider: "p1", model: "m1", messages: [{ content: "hi" }] }),
    }));
    const streamResponse = await host.waitForResponse(13);
    check("providers/stream calls streamSimple", streamResponse.payload === "streamed:m1:hi");

    host.input.write(encodeFrame({
      version: PROTOCOL_V3,
      id: 14,
      capability: "ui",
      operation: "render",
      payload: JSON.stringify({ target: "tool", name: "new_sig" }),
    }));
    const toolRenderResponse = await host.waitForResponse(14);
    const toolRenderDoc = JSON.parse(toolRenderResponse.payload);
    check(
      "ui/render tool renderer resolver",
      toolRenderResponse.ok && toolRenderDoc.kind === "component"
        && toolRenderDoc.id === "tool-card" && toolRenderDoc.text === "rendered:new_sig",
    );

    host.input.write(encodeFrame({
      version: PROTOCOL_V3,
      id: 15,
      capability: "ui",
      operation: "transform",
      payload: JSON.stringify({ target: "markdown", name: "md2", text: "hello", messageType: "user" }),
    }));
    const userTransform = await host.waitForResponse(15);
    checkEqual("markdown messageTypes filter leaves other types", JSON.parse(userTransform.payload), { text: "hello" });
    host.input.write(encodeFrame({
      version: PROTOCOL_V3,
      id: 16,
      capability: "ui",
      operation: "transform",
      payload: JSON.stringify({ target: "markdown", name: "md2", text: "hello", messageType: "assistant" }),
    }));
    const assistantTransform = await host.waitForResponse(16);
    checkEqual("markdown messageTypes filter transforms matching types", JSON.parse(assistantTransform.payload), { text: "HELLO" });

    const ctx = session.context;
    await ctx.ui.addAutocompleteProvider({
      id: "base",
      getSuggestions: () => ({ prefix: "ba", items: ["base-item"] }),
      applyCompletion: (lines, line, _col, item) => ({ lines: [`applied:${item}`], line, col: 0 }),
      shouldTriggerFileCompletion: () => false,
    });
    await ctx.ui.addAutocompleteProvider({
      id: "top",
      getSuggestions: () => null,
    });
    host.input.write(encodeFrame({
      version: PROTOCOL_V3,
      id: 17,
      capability: "ui",
      operation: "autocomplete",
      payload: JSON.stringify({ lines: ["ba"], line: 0, col: 2 }),
    }));
    const autocompleteResponse = await host.waitForResponse(17);
    checkEqual("ui/autocomplete delegates to stacked provider", JSON.parse(autocompleteResponse.payload), {
      prefix: "ba",
      items: ["base-item"],
    });
    host.input.write(encodeFrame({
      version: PROTOCOL_V3,
      id: 18,
      capability: "ui",
      operation: "applyCompletion",
      payload: JSON.stringify({ lines: ["ba"], line: 0, col: 2, item: "base-item", prefix: "ba" }),
    }));
    const applyResponse = await host.waitForResponse(18);
    checkEqual("ui/applyCompletion delegates to provider", JSON.parse(applyResponse.payload), {
      lines: ["applied:base-item"],
      line: 0,
      col: 0,
    });
    host.input.write(encodeFrame({
      version: PROTOCOL_V3,
      id: 19,
      capability: "ui",
      operation: "shouldTriggerFileCompletion",
      payload: JSON.stringify({ lines: ["ba"], line: 0, col: 2 }),
    }));
    const triggerResponse = await host.waitForResponse(19);
    checkEqual("ui/shouldTriggerFileCompletion delegates to provider", JSON.parse(triggerResponse.payload), { bool: false });

    const offInput = ctx.ui.onTerminalInput((data) => (data === "x" ? { consume: true } : undefined));
    host.input.write(encodeFrame({
      version: PROTOCOL_V3,
      id: 20,
      capability: "ui",
      operation: "terminal_input",
      payload: JSON.stringify({ data: "x" }),
    }));
    const terminalConsume = await host.waitForResponse(20);
    checkEqual("ui/terminal_input consumes matching input", JSON.parse(terminalConsume.payload), { consume: true });
    host.input.write(encodeFrame({
      version: PROTOCOL_V3,
      id: 21,
      capability: "ui",
      operation: "terminal_input",
      payload: JSON.stringify({ data: "y" }),
    }));
    const terminalPass = await host.waitForResponse(21);
    checkEqual("ui/terminal_input passes unmatched input", JSON.parse(terminalPass.payload), { consume: false });
    offInput();
    host.input.write(encodeFrame({
      version: PROTOCOL_V3,
      id: 22,
      capability: "ui",
      operation: "custom",
      payload: JSON.stringify({ document: { kind: "component", id: "c-doc", text: "hi", children: [] } }),
    }));
    const customDispatch = await host.waitForResponse(22);
    const customDoc = JSON.parse(customDispatch.payload);
    check("ui/custom dispatch normalizes document", customDoc.kind === "component" && customDoc.id === "c-doc" && customDoc.text === "hi");

    await ctx.getContext();
    check(
      "context getContext refreshes properties",
      ctx.mode === "auto"
        && ctx.hasUI === true
        && ctx.provider === "prov"
        && ctx.model === "m1"
        && ctx.thinkingLevel === "high"
        && ctx.scopedModels[0].id === "m1"
        && ctx.signal.aborted === false,
    );
    check("context isProjectTrusted", (await ctx.isProjectTrusted()) === true);
    check(
      "sessionManager read-only methods",
      (await ctx.sessionManager.getCwd()) === "/tmp/ws"
        && (await ctx.sessionManager.getSessionDir()) === "/tmp/ws/sessions"
        && (await ctx.sessionManager.getSessionId()) === "sid-1"
        && (await ctx.sessionManager.getSessionFile()) === "/tmp/ws/session.jsonl"
        && (await ctx.sessionManager.getSessionName()) === "demo"
        && (await ctx.sessionManager.getHeader()).sessionName === "demo"
        && (await ctx.sessionManager.getEntries()).length === 1
        && (await ctx.sessionManager.getEntry("e1")).id === "e1"
        && (await ctx.sessionManager.getEntry("missing")) === null
        && (await ctx.sessionManager.getBranch()).length === 1
        && (await ctx.sessionManager.getTree()).leaf === "e1"
        && (await ctx.sessionManager.getLeafId()) === "e1"
        && (await ctx.sessionManager.getLeafEntry()).id === "e1"
        && (await ctx.sessionManager.getLabel("e1"))[0].label === "L"
        && (await ctx.sessionManager.buildContextEntries()).length === 1
        && (await ctx.sessionManager.buildSessionProjection()).sessionName === "demo",
    );
    const providerInfo = await ctx.modelRegistry.getProvider();
    const providerAuth = await ctx.modelRegistry.getProviderAuth("prov");
    const streamFallback = await ctx.modelRegistry.streamSimple("m1", [{ role: "user", content: "hi" }]);
    const completeFallback = await ctx.modelRegistry.complete("m1", [{ role: "user", content: "hi" }]);
    check(
      "modelRegistry methods and structured stream fallback",
      providerInfo.provider === "prov"
        && providerAuth.provider === "prov"
        && (await ctx.modelRegistry.getThinkingLevel()) === "high"
        && (await ctx.modelRegistry.getScopedModels())[0].id === "m1"
        && (await ctx.modelRegistry.getModel()).model === "m1"
        && streamFallback.ok === false && streamFallback.error.includes("model streaming")
        && completeFallback.ok === false && completeFallback.error.includes("model streaming"),
    );
    check(
      "context idle/prompt/usage methods",
      (await ctx.isIdle()) === true
        && (await ctx.hasPendingMessages()) === false
        && (await ctx.getContextUsage()).tokens === 10
        && (await ctx.getSystemPrompt()) === "sys"
        && (await ctx.getSystemPromptOptions()).options === true
        && (await ctx.waitForIdle(100)).waitedMs === 5,
    );
    const listed = await ctx.tools();
    const activeListed = await ctx.tools.getActive();
    const executed = await ctx.executeTool("host_tool", { x: 1 });
    const failedExecuted = await ctx.executeTool("boom", {});
    const abortedController = new AbortController();
    abortedController.abort();
    const abortedExecuted = await ctx.executeTool("host_tool", {}, { signal: abortedController.signal });
    check(
      "context tools callable and executeTool normalizes results/errors",
      Array.isArray(listed) && listed.length === 2
        && Array.isArray(activeListed) && activeListed.length === 1
        && executed.content[0].text === "host:{\"x\":1}"
        && executed.structuredContent.ok === true
        && executed.details.d === 1
        && executed.usage.tokens === 1
        && executed.nestedCalls === 0
        && failedExecuted.isError === true
        && failedExecuted.content[0].text === "failed"
        && abortedExecuted.isError === true
        && abortedExecuted.content[0].text === "aborted",
    );
    await ctx.compact("tight");
    await ctx.newSession({ name: "fresh" });
    await ctx.fork("e1", { resume: true });
    await ctx.navigateTree("e2", { mode: "branch" });
    await ctx.switchSession("/tmp/ws/session.jsonl");
    await ctx.reload();
    await ctx.abort();
    await ctx.shutdown("bye");
    const actionOps = host.state.requests
      .filter((item) => item.kind === "callback" && item.capability === "action")
      .map((item) => ({ op: item.operation, payload: JSON.parse(item.payload) }));
    check(
      "context action helpers queue expected operations",
      actionOps.some((item) => item.op === "session.compact" && item.payload.instructions === "tight")
        && actionOps.some((item) => item.op === "session.new" && item.payload.name === "fresh")
        && actionOps.some((item) => item.op === "session.fork" && item.payload.entry === "e1" && item.payload.resume === true)
        && actionOps.some((item) => item.op === "session.navigateTree" && item.payload.target === "e2")
        && actionOps.some((item) => item.op === "session.switch" && item.payload.path === "/tmp/ws/session.jsonl")
        && actionOps.some((item) => item.op === "session.reload")
        && actionOps.some((item) => item.op === "session.abort")
        && actionOps.some((item) => item.op === "session.shutdown" && item.payload.reason === "bye"),
    );

    const chosen = await ctx.ui.select("Pick", ["a", "b"], { timeout: 25, blockedKind: "busy" });
    const selectCallback = host.state.callbacks
      .filter((item) => item.capability === "ui" && item.operation === "select")
      .pop();
    const selectPayload = JSON.parse(selectCallback.payload);
    check(
      "ui dialogs pass timeout_ms/blocked_kind and return host result",
      chosen.value === "chosen" && selectPayload.timeout_ms === 25 && selectPayload.blocked_kind === "busy",
    );
    const abortDialogController = new AbortController();
    abortDialogController.abort();
    const callbacksBefore = host.state.callbacks.length;
    const abortedDialog = await ctx.ui.select("Pick", ["a"], { signal: abortDialogController.signal });
    check(
      "ui dialog aborted signal returns default without host callback",
      abortedDialog.cancelled === true && abortedDialog.value === ""
        && host.state.callbacks.length === callbacksBefore,
    );
    check(
      "ui callback helpers return host values",
      (await ctx.ui.getEditorText()) === "editor text"
        && (await ctx.ui.getToolsExpanded()) === true
        && (await ctx.ui.setToolsExpanded(false)).expanded === false
        && (await ctx.ui.setWorkingMessage("working")).constructor === Object
        && (await ctx.ui.setWorkingVisible(true)).constructor === Object
        && (await ctx.ui.setWorkingIndicator(["a", "b"], 100)).constructor === Object
        && (await ctx.ui.setHiddenThinkingLabel("thinking")).constructor === Object
        && (await ctx.ui.setTheme("dark")).success === true,
    );
    const themes = await ctx.ui.getAllThemes();
    const theme = await ctx.ui.getTheme("dark");
    check(
      "theme object exposes helpers and colors",
      themes.length === 1
        && themes[0].name === "dark"
        && theme.name === "dark"
        && theme.appearance === "dark"
        && theme.colors.accent === "#ff0000"
        && theme.fg("#ff0000", "x").includes("\x1b[38;2;255;0;0m")
        && theme.bold("b").includes("\x1b[1m")
        && theme.italic("i").includes("\x1b[3m")
        && theme.underline("u").includes("\x1b[4m")
        && theme.strikethrough("s").includes("\x1b[9m")
        && theme.style(["bold", "underline"], "st").includes("\x1b[1m")
        && theme.style(["bold", "underline"], "st").includes("\x1b[4m"),
    );
    const editorComponent = await ctx.ui.getEditorComponent();
    const setEditorResult = await ctx.ui.setEditorComponent({
      version: 1,
      kind: "component",
      id: "new-ed",
      title: "",
      text: "",
      children: [],
    });
    check(
      "editor component get/set",
      editorComponent.id === "ed"
        && setEditorResult.document.id === "new-ed",
    );
    const customResult = await ctx.ui.custom(async () => ({
      document: { version: 1, kind: "component", id: "cust", title: "", text: "custom", children: [] },
      overlay: true,
      overlay_options: { width: 40 },
    }), { timeout_ms: 100 });
    check(
      "ui.custom supports factory wrapper and returns result",
      customResult.action === "submit" && customResult.value === "custom" && customResult.cancelled === false,
    );
    const customCallback = host.state.callbacks
      .filter((item) => item.capability === "ui" && item.operation === "custom")
      .pop();
    const customPayload = JSON.parse(customCallback.payload);
    check(
      "ui.custom payload includes document/overlay/timeout",
      customPayload.document.id === "cust"
        && customPayload.overlay === true
        && customPayload.overlay_options.width === 40
        && customPayload.timeout_ms === 100,
    );

    const interactiveEvents = [
      { kind: "key", key: "x", focus: "in1" },
      { kind: "key", key: "enter", focus: "in1" },
    ];
    const customUpdates = [];
    host.state.callbackResponses.set("ui/custom", (payload) => {
      if (payload.interactive && payload.document?.id === "one-shot") {
        return { action: "submit", value: "fallback", cancelled: false };
      }
      if (payload.interactive) return { ok: true, session: "sess-ts" };
      return { action: "submit", value: payload.document?.text ?? "", cancelled: false };
    });
    host.state.callbackResponses.set("ui/custom_event", () => interactiveEvents.shift() ?? { kind: "timeout" });
    host.state.callbackResponses.set("ui/custom_update", (payload) => {
      customUpdates.push(payload);
      return { ok: true };
    });
    host.state.callbackResponses.set("ui/renderer_update", (payload) => ({ ok: true, target: payload.target, name: payload.name }));
    let initEventSeen = null;
    let updatesSeen = 0;
    let invalidationsSeen = 0;
    const interactiveResult = await ctx.ui.custom((event, _ctx) => {
      initEventSeen = event;
      event.requestRender();
      let count = 0;
      return {
        update() { updatesSeen += 1; },
        invalidate() { invalidationsSeen += 1; },
        render() {
          return {
            document: { version: 1, kind: "component", id: "int", title: "", text: `count:${count}`, children: [] },
          };
        },
        handleInput(key) {
          if (key === "x") count += 1;
          if (key === "enter") this.close({ action: "submit", value: "done", cancelled: false });
        },
      };
    }, { interactive: true, timeout_ms: 2000, overlay: true, overlay_options: { width: 40 } });
    check(
      "interactive custom loop init key update close",
      initEventSeen && initEventSeen.kind === "init"
        && typeof initEventSeen.requestRender === "function"
        && interactiveResult.action === "submit"
        && interactiveResult.value === "done"
        && interactiveResult.cancelled === false
        && customUpdates.length === 3
        && customUpdates[0].session === "sess-ts"
        && customUpdates[0].document.text === "count:0"
        && customUpdates[1].document.text === "count:1"
        && customUpdates[2].close === true
        && customUpdates[2].result.value === "done"
        && updatesSeen === 2
        && invalidationsSeen === 2,
    );
    const interactiveCustom = host.state.callbacks
      .filter((item) => item.capability === "ui" && item.operation === "custom" && JSON.parse(item.payload).interactive === true)
      .pop();
    const interactiveCustomPayload = JSON.parse(interactiveCustom.payload);
    check(
      "interactive custom payload advertises session mode",
      interactiveCustomPayload.document.id === "int"
        && interactiveCustomPayload.overlay === true
        && interactiveCustomPayload.overlay_options.width === 40
        && interactiveCustomPayload.timeout_ms === 2000,
    );
    const eventCalls = host.state.callbacks
      .filter((item) => item.capability === "ui" && item.operation === "custom_event")
      .map((item) => JSON.parse(item.payload));
    check(
      "interactive custom polls events with increasing seq",
      eventCalls.length === 2
        && eventCalls[0].session === "sess-ts" && eventCalls[0].seq === 0
        && eventCalls[1].session === "sess-ts" && eventCalls[1].seq === 1
        && eventCalls[0].timeout_ms === 200,
    );
    const fallbackResult = await ctx.ui.custom(
      { version: 1, kind: "component", id: "one-shot", title: "", text: "legacy", children: [] },
      { interactive: true },
    );
    check(
      "interactive custom falls back to one-shot without host session",
      fallbackResult.action === "submit" && fallbackResult.value === "fallback",
    );
    const rendererResult = await ctx.ui.updateRenderer("tool", "read_file", {
      version: 1, kind: "component", id: "r-upd", title: "", text: "new tool", children: [],
    });
    const rendererUpdateCallback = host.state.callbacks
      .filter((item) => item.capability === "ui" && item.operation === "renderer_update")
      .pop();
    const rendererUpdatePayload = JSON.parse(rendererUpdateCallback.payload);
    check(
      "updateRenderer forwards target name extension and document",
      rendererResult.ok === true
        && rendererUpdatePayload.target === "tool"
        && rendererUpdatePayload.name === "read_file"
        && rendererUpdatePayload.document.id === "r-upd"
        && rendererUpdatePayload.document.text === "new tool",
    );
  } finally {
    session.stop();
    if (previousKey === undefined) delete process.env.EXT_SDK_KEY;
    else process.env.EXT_SDK_KEY = previousKey;
    if (previousHeader === undefined) delete process.env.EXT_SDK_HEADER;
    else process.env.EXT_SDK_HEADER = previousHeader;
  }
}

framingTests();
hookAliasTests();
await protocolLimitTests();
await extrasTests();
await apiCoverageTests();
await dispatchCoverageTests();
await childProcessTests();
console.log(`ok: ${checks.length} TypeScript SDK self-test checks`);
