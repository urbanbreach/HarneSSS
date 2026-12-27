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
    notifications: [],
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
          if (message.capability === "context" && message.operation === "flag") {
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

framingTests();
hookAliasTests();
await protocolLimitTests();
await extrasTests();
await childProcessTests();
console.log(`ok: ${checks.length} TypeScript SDK self-test checks`);
