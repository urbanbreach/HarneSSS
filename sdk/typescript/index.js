import process from "node:process";
import { exec as execProcess } from "node:child_process";

export const API_VERSION = 1;
export const PROTOCOL_V2 = 2;
export const PROTOCOL_V3 = 3;
export const FRAME_MAGIC = "HNS1";
export const FRAME_VERSION = 1;
export const FRAME_HEADER_BYTES = 20;
export const MAX_FRAME_PAYLOAD = 64 * 1024 * 1024;
export const MAX_MESSAGE_BYTES = 1024 * 1024;
export const MAX_CONTROL_BYTES = 65536;
const MAX_MESSAGE_ERROR_BYTES = 4096;
const MAX_MESSAGE_FRAME_BYTES = MAX_MESSAGE_BYTES + 4096;
const MAX_STREAM_CHUNKS = 4096;

export const ACTION_OPERATIONS = Object.freeze([
  "session.compact",
  "session.new",
  "session.switch",
  "session.fork",
  "session.navigateTree",
  "session.rename",
  "session.label",
  "session.appendEntry",
  "session.appendUsage",
  "session.abort",
  "session.reload",
  "session.message",
  "session.setName",
  "session.setModel",
  "session.setThinking",
  "session.shutdown",
  "session.waitForIdle",
  "session.getContextUsage",
  "session.getSystemPrompt",
  "session.getSystemPromptOptions",
  "session.getMcpServers",
  "session.getCommands",
  "session.getSettings",
  "model.set",
  "thinking.set",
  "tools.setActive",
  "tools.execute",
  "tools.getActive",
  "tools.getAll",
  "process.exec",
]);

export const REGISTRY_KINDS = Object.freeze([
  "tool",
  "command",
  "shortcut",
  "provider",
  "mcp",
  "renderer",
  "flag",
  "pending_namespace",
]);

const MAX_UI_CANVAS_BYTES = 8192;
const MAX_FLAG_TEXT_BYTES = 4096;
const MAX_MARKDOWN_OUTPUT_BYTES = MAX_CONTROL_BYTES;
const MAX_EVENT_BATCH = 64;
const MAX_PENDING_NAMESPACE_TOOLS = 64;
const MAX_ACTION_WAIT_MS = 30000;
const RESPONSE_HANDLED = Symbol("response_handled");
const RENDERER_TARGETS = Object.freeze(["tool", "message", "entry", "markdown", "component"]);
const UI_DOCUMENT_KINDS = new Set([
  "dialog", "picker", "notification", "widget", "component", "overlay",
  "header", "footer", "editor", "renderer",
]);

export class FrameError extends Error {
  constructor(message, code) {
    super(message);
    this.name = "FrameError";
    this.code = code;
  }
}

const CRC32C_TABLE = new Uint32Array(256);
for (let index = 0; index < 256; index += 1) {
  let crc = index;
  for (let bit = 0; bit < 8; bit += 1) {
    crc = crc & 1 ? (crc >>> 1) ^ 0x82f63b78 : crc >>> 1;
  }
  CRC32C_TABLE[index] = crc >>> 0;
}

export function crc32c(bytes) {
  const buffer = Buffer.isBuffer(bytes) ? bytes : Buffer.from(bytes);
  let crc = 0xffffffff;
  for (let index = 0; index < buffer.length; index += 1) {
    crc = CRC32C_TABLE[(crc ^ buffer[index]) & 0xff] ^ (crc >>> 8);
  }
  return (crc ^ 0xffffffff) >>> 0;
}

export function encodeFrame(value, options = {}) {
  const maxPayload = options.maxPayload ?? MAX_FRAME_PAYLOAD;
  let payload;
  if (Buffer.isBuffer(value)) {
    payload = value;
  } else if (value instanceof Uint8Array) {
    payload = Buffer.from(value);
  } else if (typeof value === "string") {
    payload = Buffer.from(value, "utf8");
  } else {
    payload = Buffer.from(JSON.stringify(value), "utf8");
  }
  if (payload.length > maxPayload) {
    throw new FrameError(`frame payload exceeds ${maxPayload} bytes`, "TOO_LARGE");
  }
  const header = Buffer.allocUnsafe(FRAME_HEADER_BYTES);
  header.write(FRAME_MAGIC, 0, 4, "ascii");
  header[4] = FRAME_VERSION;
  header[5] = 0;
  header[6] = 0;
  header[7] = 0;
  header.writeBigUInt64LE(BigInt(payload.length), 8);
  header.writeUInt32LE(crc32c(payload), 16);
  return Buffer.concat([header, payload], FRAME_HEADER_BYTES + payload.length);
}

export function decodeFrame(buffer, options = {}) {
  const bytes = Buffer.isBuffer(buffer) ? buffer : Buffer.from(buffer);
  if (bytes.length < FRAME_HEADER_BYTES) return null;
  if (bytes.toString("ascii", 0, 4) !== FRAME_MAGIC) {
    throw new FrameError("bad frame magic", "BAD_MAGIC");
  }
  if (bytes[4] !== FRAME_VERSION) {
    throw new FrameError("unsupported frame version", "BAD_VERSION");
  }
  if (bytes[5] !== 0 || bytes[6] !== 0 || bytes[7] !== 0) {
    throw new FrameError("reserved frame header bytes must be zero", "BAD_HEADER");
  }
  const rawLength = bytes.readBigUInt64LE(8);
  const maxPayload = options.maxPayload ?? MAX_FRAME_PAYLOAD;
  if (rawLength > BigInt(maxPayload)) {
    throw new FrameError("frame payload too large", "TOO_LARGE");
  }
  const length = Number(rawLength);
  const total = FRAME_HEADER_BYTES + length;
  if (bytes.length < total) return null;
  const expected = bytes.readUInt32LE(16);
  const payload = bytes.subarray(FRAME_HEADER_BYTES, total);
  if (crc32c(payload) !== expected) {
    throw new FrameError("frame checksum mismatch", "CHECKSUM");
  }
  return { payload: Buffer.from(payload), consumed: total };
}

export class FrameDecoder {
  constructor(options = {}) {
    this.maxPayload = options.maxPayload ?? MAX_FRAME_PAYLOAD;
    this.buffer = Buffer.alloc(0);
  }

  push(chunk) {
    const bytes = typeof chunk === "string" ? Buffer.from(chunk, "utf8") : Buffer.from(chunk);
    this.buffer = this.buffer.length === 0 ? bytes : Buffer.concat([this.buffer, bytes]);
  }

  next() {
    const decoded = decodeFrame(this.buffer, { maxPayload: this.maxPayload });
    if (decoded === null) return null;
    this.buffer = this.buffer.subarray(decoded.consumed);
    return decoded.payload;
  }
}

function isToken(value, maxLength = 64) {
  return typeof value === "string" && value.length > 0 && value.length <= maxLength && /^[A-Za-z0-9._-]+$/.test(value);
}

function isEventTopic(value) {
  return typeof value === "string"
    && value.length > 0
    && value.length <= 128
    && /^[A-Za-z0-9._:-]+$/.test(value);
}

function isRegistryName(value) {
  return typeof value === "string"
    && value.length > 0
    && value.length <= 128
    && value !== "."
    && value !== ".."
    && /^[A-Za-z0-9._:+@-]+$/.test(value);
}

function parseJsonOr(value, fallback = null) {
  if (typeof value !== "string" || value.length === 0) return fallback;
  try {
    return JSON.parse(value);
  } catch {
    return fallback;
  }
}

function printableString(value, maxLength = 256) {
  if (typeof value !== "string") return false;
  if (value.length === 0 || value.length > maxLength) return false;
  for (let index = 0; index < value.length; index += 1) {
    const code = value.charCodeAt(index);
    if (code < 0x20 || code === 0x7f) return false;
  }
  return true;
}

function cloneJson(value) {
  return JSON.parse(JSON.stringify(value));
}

function stripFunctions(value) {
  if (value === undefined) return {};
  try {
    const encoded = JSON.stringify(value);
    return encoded === undefined ? {} : JSON.parse(encoded);
  } catch {
    return {};
  }
}

function plainObject(value) {
  return value && typeof value === "object" && !Array.isArray(value) ? value : null;
}

function registryIdentity(kind, definition) {
  const source = plainObject(definition);
  if (!source) return undefined;
  const pick = (...keys) => {
    for (const key of keys) {
      if (typeof source[key] === "string" && source[key].length > 0) return source[key];
    }
    return undefined;
  };
  if (kind === "provider") return pick("id", "name", "provider");
  if (kind === "shortcut") return pick("name", "id", "chord");
  if (kind === "command") return pick("name", "id", "command");
  if (kind === "mcp") return pick("name", "id");
  return pick("name", "id");
}

function cloneJsonSafe(value) {
  try {
    return cloneJson(value);
  } catch {
    return plainObject(stripFunctions(value));
  }
}

const TOOL_ANNOTATION_KEYS = Object.freeze(["readOnlyHint", "destructiveHint", "idempotentHint", "openWorldHint"]);

function normalizeToolAnnotations(source) {
  const annotations = plainObject(source);
  if (!annotations) return null;
  const normalized = {};
  for (const key of TOOL_ANNOTATION_KEYS) {
    if (typeof annotations[key] === "boolean") normalized[key] = annotations[key];
  }
  return Object.keys(normalized).length > 0 ? normalized : null;
}

function normalizeToolNamespace(source) {
  if (typeof source === "string" && source.length > 0) return source;
  const ns = plainObject(source);
  if (!ns) return undefined;
  const normalized = {};
  if (typeof ns.name === "string" && ns.name.length > 0) normalized.name = ns.name;
  if (Array.isArray(ns.aliases)) normalized.aliases = ns.aliases.filter((item) => typeof item === "string");
  if (typeof ns.description === "string") normalized.description = ns.description;
  if (typeof ns.instructions === "string") normalized.instructions = ns.instructions;
  return Object.keys(normalized).length > 0 ? normalized : undefined;
}

function toolMetadataPayload(source) {
  const payload = {};
  const src = plainObject(source) ?? {};
  if (typeof src.idempotent === "boolean") payload.idempotent = src.idempotent;
  const annotations = normalizeToolAnnotations(src.annotations);
  if (annotations) payload.annotations = annotations;
  const namespace = normalizeToolNamespace(src.namespace);
  if (namespace !== undefined) payload.namespace = namespace;
  if (typeof src.label === "string") payload.label = src.label;
  const promptSnippet = src.promptSnippet ?? src.prompt_snippet;
  if (typeof promptSnippet === "string") payload.promptSnippet = promptSnippet;
  const promptGuidelines = src.promptGuidelines ?? src.prompt_guidelines;
  if (Array.isArray(promptGuidelines)) {
    payload.promptGuidelines = promptGuidelines.filter((item) => typeof item === "string");
  }
  if (typeof src.exposure === "string" && src.exposure.length > 0) payload.exposure = src.exposure;
  const outputSchema = src.outputSchema ?? src.output_schema;
  if (plainObject(outputSchema)) payload.outputSchema = cloneJsonSafe(outputSchema) ?? outputSchema;
  const executionMode = src.executionMode ?? src.execution_mode;
  if (typeof executionMode === "string" && executionMode.length > 0) payload.executionMode = executionMode;
  const defaultActive = src.defaultActive ?? src.default_active;
  if (typeof defaultActive === "boolean") payload.defaultActive = defaultActive;
  const reaches = src.reachesTools ?? src.reaches_tools;
  if (reaches === "all") payload.reachesTools = "all";
  else if (Array.isArray(reaches)) payload.reachesTools = reaches.filter((item) => typeof item === "string");
  const constrainedSampling = src.constrainedSampling ?? src.constrained_sampling;
  if (plainObject(constrainedSampling)) {
    payload.constrainedSampling = cloneJsonSafe(constrainedSampling) ?? constrainedSampling;
  }
  return payload;
}

function registryToolPayload(source) {
  const parameters = source.parameters ?? source.inputSchema ?? source.schema;
  const payload = {
    description: typeof source.description === "string" ? source.description : "",
    parameters: plainObject(parameters) ?? defaultToolParameters(),
  };
  Object.assign(payload, toolMetadataPayload(source));
  return payload;
}

function toolDescriptorPayload(tool) {
  const payload = {
    name: tool.name,
    description: typeof tool.description === "string" ? tool.description : "",
    parameters: tool.parameters ?? defaultToolParameters(),
  };
  Object.assign(payload, toolMetadataPayload(tool));
  return payload;
}

function normalizeToolDefinition(nameOrDefinition, maybeExecute) {
  let definition;
  if (typeof nameOrDefinition === "string") {
    definition =
      typeof maybeExecute === "function"
        ? { name: nameOrDefinition, execute: maybeExecute }
        : { name: nameOrDefinition, ...(plainObject(maybeExecute) ?? {}) };
  } else if (plainObject(nameOrDefinition)) {
    definition = { ...nameOrDefinition };
  } else {
    throw new TypeError("invalid tool definition");
  }
  if (!isToken(definition.name)) throw new Error("invalid extension tool name");
  if (typeof definition.description !== "string") definition.description = "";
  const parameters = definition.parameters ?? definition.inputSchema ?? definition.schema;
  definition.parameters = plainObject(parameters) ?? defaultToolParameters();
  return definition;
}

export function defineTool(nameOrDefinition, maybeExecute) {
  return normalizeToolDefinition(nameOrDefinition, maybeExecute);
}

function commandTextValid(value, maxLength) {
  if (typeof value !== "string" || value.length > maxLength) return false;
  for (let index = 0; index < value.length; index += 1) {
    const code = value.charCodeAt(index);
    if (code < 0x20 || code === 0x7f) return false;
  }
  return true;
}

function registryCommandPayload(source) {
  const description = typeof source.description === "string" ? source.description : "";
  const hint = source.argument_hint ?? source.argumentHint;
  const argumentHint = typeof hint === "string" ? hint : "";
  const completions = [];
  if (Array.isArray(source.completions)) {
    for (const item of source.completions) {
      if (completions.length >= 64) break;
      if (typeof item !== "string" || item.length === 0 || !commandTextValid(item, 256)) continue;
      if (!completions.includes(item)) completions.push(item);
    }
  }
  return { description, argument_hint: argumentHint, completions };
}

function registryShortcutPayload(source) {
  const payload = {};
  for (const key of ["chord", "command", "action", "kind", "target"]) {
    if (typeof source[key] === "string" && source[key].length > 0) payload[key] = source[key];
  }
  return payload;
}

function registryProviderEntryPayload(source) {
  const payload = {};
  if (typeof source.baseUrl === "string") payload.baseUrl = source.baseUrl;
  if (typeof source.api === "string") payload.api = source.api;
  if (Array.isArray(source.models)) payload.models = source.models;
  return payload;
}

function registryProviderPayload(source) {
  const providers = plainObject(source.providers);
  if (providers) {
    const normalized = {};
    for (const [id, entry] of Object.entries(providers)) {
      const provider = plainObject(entry);
      if (provider) normalized[id] = registryProviderEntryPayload(provider);
    }
    const payload = { providers: normalized };
    if (Array.isArray(source.models)) payload.models = source.models;
    return payload;
  }
  return registryProviderEntryPayload(source);
}

function registryMcpPayload(source) {
  const payload = {};
  for (const key of ["transport", "command", "url", "exposure"]) {
    if (typeof source[key] === "string") payload[key] = source[key];
  }
  if (Array.isArray(source.args)) payload.args = source.args.filter((item) => typeof item === "string");
  const env = plainObject(source.env);
  if (env) payload.env = env;
  const headers = plainObject(source.headers);
  if (headers) payload.headers = headers;
  if (typeof source.enabled === "boolean") payload.enabled = source.enabled;
  const timeout = source.timeout_ms ?? source.timeoutMs;
  if (typeof timeout === "number" && Number.isInteger(timeout) && timeout >= 0) payload.timeout_ms = timeout;
  const protocol = source.protocol_version ?? source.protocolVersion;
  if (typeof protocol === "string") payload.protocol_version = protocol;
  return payload;
}

function mcpDeclarationPayload(entry) {
  const payload = registryMcpPayload(entry);
  if (typeof entry.name === "string") payload.name = entry.name;
  return payload;
}

function boundUtf8(text, maxBytes) {
  if (Buffer.byteLength(text, "utf8") <= maxBytes) return text;
  let bounded = Buffer.from(text, "utf8").subarray(0, maxBytes).toString("utf8");
  while (Buffer.byteLength(bounded, "utf8") > maxBytes) bounded = bounded.slice(0, -1);
  return bounded;
}

function safeUiText(value, maxBytes, fallback = "") {
  const source = typeof value === "string" ? value : value === undefined || value === null ? "" : String(value);
  let filtered = "";
  for (const ch of source) {
    if (ch === "\n" || ch === "\t") {
      filtered += ch;
      continue;
    }
    const code = ch.codePointAt(0);
    if (code < 0x20 || code === 0x7f) continue;
    if (code >= 0x80 && code <= 0x9f) continue;
    if (code >= 0x202a && code <= 0x202e) continue;
    if (code >= 0x2066 && code <= 0x2069) continue;
    if (code === 0x200e || code === 0x200f) continue;
    filtered += ch;
  }
  let bounded = boundUtf8(filtered, maxBytes);
  if (bounded.trim().length === 0) bounded = boundUtf8(String(fallback ?? ""), maxBytes);
  return bounded;
}

function normalizeFlagDefinition(name, definition) {
  if (!isToken(name)) throw new Error("invalid flag name");
  const source = plainObject(definition) ?? {};
  const type = source.type;
  if (type !== "boolean" && type !== "string") {
    throw new Error("flag type must be 'boolean' or 'string'");
  }
  let defaultValue;
  if (type === "boolean") {
    if (source.default !== undefined && typeof source.default !== "boolean") {
      throw new Error("boolean flag default must be a boolean");
    }
    defaultValue = source.default === true;
  } else {
    if (source.default !== undefined && typeof source.default !== "string") {
      throw new Error("string flag default must be a string");
    }
    defaultValue = safeUiText(source.default ?? "", MAX_FLAG_TEXT_BYTES, "");
  }
  const description = safeUiText(source.description, MAX_FLAG_TEXT_BYTES, `Flag ${name}`);
  return { name, description, type, default: defaultValue };
}

function flagDefinitionPayload(flag) {
  return { description: flag.description, type: flag.type, default: flag.default };
}

function registryFlagPayload(name, source) {
  return flagDefinitionPayload(normalizeFlagDefinition(name, source));
}

function registryRendererPayload(name, source) {
  const renderer = plainObject(source.renderer);
  let target = typeof source.target === "string" ? source.target : "";
  if (!RENDERER_TARGETS.includes(target) && renderer && typeof renderer.target === "string") {
    target = renderer.target;
  }
  if (!RENDERER_TARGETS.includes(target) && RENDERER_TARGETS.includes(source.kind)) {
    target = source.kind;
  }
  if (!RENDERER_TARGETS.includes(target)) {
    throw new Error(`renderer ${name} requires target 'tool', 'message', 'entry', 'markdown', or 'component'`);
  }
  if (source.capability !== undefined && source.capability !== "ui") {
    throw new Error(`renderer ${name} capability must be 'ui'`);
  }
  const operation = typeof source.operation === "string" && source.operation.length > 0 && source.operation.length <= 64
    ? source.operation
    : target === "markdown"
      ? "transform"
      : "render";
  return { target, capability: "ui", operation };
}

function registryDefinitionPayload(kind, name, source) {
  const definition = plainObject(stripFunctions(plainObject(source) ?? {})) ?? {};
  if (kind === "tool") return registryToolPayload(definition);
  if (kind === "command") return registryCommandPayload(definition);
  if (kind === "shortcut") return registryShortcutPayload(definition);
  if (kind === "provider") return registryProviderPayload(definition);
  if (kind === "mcp") return registryMcpPayload(definition);
  if (kind === "renderer") return registryRendererPayload(name, definition);
  if (kind === "flag") return registryFlagPayload(name, definition);
  if (kind === "pending_namespace") {
    return { description: safeUiText(definition.description, MAX_FLAG_TEXT_BYTES, `Pending namespace ${name}`) };
  }
  return {};
}

const EVENT_ALIASES = new Map([
  ["input", "input"],
  ["tool_call", "before-tool"],
  ["before_tool_call", "before-tool"],
  ["before-tool-call", "before-tool"],
  ["before-tool", "before-tool"],
  ["before_tool", "before-tool"],
  ["after_tool_call", "after-tool"],
  ["after-tool-call", "after-tool"],
  ["after-tool", "after-tool"],
  ["after_tool", "after-tool"],
  ["user_bash", "user-bash"],
  ["user-bash", "user-bash"],
  ["user_shell", "user-shell"],
  ["user-shell", "user-shell"],
  ["model_response", "model-response"],
  ["model-response", "model-response"],
  ["model_response_end", "model-response"],
  ["runtime_tick", "tick"],
  ["runtime.tick", "tick"],
  ["tick", "tick"],
]);

export function normalizeEventName(event) {
  const raw = String(event ?? "").trim();
  if (EVENT_ALIASES.has(raw)) return EVENT_ALIASES.get(raw);
  if (raw.includes(".")) {
    const tail = raw.slice(raw.lastIndexOf(".") + 1);
    if (EVENT_ALIASES.has(tail)) return EVENT_ALIASES.get(tail);
  }
  const normalized = raw.replace(/_/g, "-");
  if (EVENT_ALIASES.has(normalized)) return EVENT_ALIASES.get(normalized);
  return normalized;
}

function boundedErrorMessage(value, maxBytes = MAX_MESSAGE_ERROR_BYTES) {
  const text = String(value ?? "");
  if (Buffer.byteLength(text, "utf8") <= maxBytes) return text;
  let bounded = Buffer.from(text, "utf8").subarray(0, maxBytes).toString("utf8");
  while (Buffer.byteLength(bounded, "utf8") > maxBytes) bounded = bounded.slice(0, -1);
  return bounded;
}

function encodeProtocolMessage(message, label = "extension message") {
  if (!message || typeof message !== "object" || Array.isArray(message)) {
    throw new FrameError("invalid extension message", "INVALID");
  }
  let payload = "";
  if ("payload" in message) {
    if (typeof message.payload !== "string") {
      throw new FrameError(`${label} payload must be a string`, "INVALID");
    }
    payload = message.payload;
    if (Buffer.byteLength(payload, "utf8") > MAX_MESSAGE_BYTES) {
      throw new FrameError(`${label} payload exceeds ${MAX_MESSAGE_BYTES} bytes`, "TOO_LARGE");
    }
  }
  if (typeof message.error === "string" && Buffer.byteLength(message.error, "utf8") > MAX_MESSAGE_ERROR_BYTES) {
    throw new FrameError(`${label} error exceeds ${MAX_MESSAGE_ERROR_BYTES} bytes`, "TOO_LARGE");
  }
  if (message.kind === "stream") {
    if (!Number.isInteger(message.seq) || message.seq < 0 || message.seq >= MAX_STREAM_CHUNKS) {
      throw new FrameError("extension stream sequence is invalid or exceeds its bound", "INVALID");
    }
    if (typeof message.error === "string" && message.error.length > 0) {
      if (payload.length > 0 || message.final !== true) {
        throw new FrameError("invalid extension stream error frame", "INVALID");
      }
    }
  }
  let encoded;
  try {
    encoded = JSON.stringify(message);
  } catch {
    throw new FrameError(`${label} is not serializable`, "INVALID");
  }
  if (encoded === undefined) throw new FrameError(`${label} is not serializable`, "INVALID");
  const bytes = Buffer.from(encoded, "utf8");
  if (bytes.length > MAX_MESSAGE_FRAME_BYTES) {
    throw new FrameError(`${label} exceeds ${MAX_MESSAGE_FRAME_BYTES} bytes`, "TOO_LARGE");
  }
  return encodeFrame(bytes);
}

function normalizeCapabilities(values) {
  const output = [];
  if (!Array.isArray(values)) return output;
  for (const value of values) {
    if (!isToken(value)) continue;
    if (!output.includes(value)) output.push(value);
  }
  return output;
}

function defaultToolParameters() {
  return { type: "object", properties: {}, additionalProperties: false };
}

function normalizeToolContentBlocks(content) {
  if (typeof content === "string") {
    return content.length > 0 ? [{ type: "text", text: content }] : [];
  }
  if (!Array.isArray(content)) return null;
  const blocks = [];
  for (const item of content) {
    if (typeof item === "string") {
      blocks.push({ type: "text", text: item });
    } else if (plainObject(item)) {
      blocks.push({ ...item });
    }
  }
  return blocks;
}

function normalizeToolResult(result, options = {}) {
  const allowHostMeta = options.allowHostMeta === true;
  if (result === undefined || result === null) {
    return { content: [], isError: false };
  }
  if (typeof result === "string") {
    return { content: result.length > 0 ? [{ type: "text", text: result }] : [], isError: false };
  }
  if (typeof result !== "object" || Array.isArray(result)) {
    return { content: [{ type: "text", text: String(result) }], isError: false };
  }
  const source = result;
  let blocks = null;
  if (source.content !== undefined) blocks = normalizeToolContentBlocks(source.content);
  if (blocks === null && typeof source.text === "string") blocks = normalizeToolContentBlocks(source.text);
  let structuredFallback;
  if (blocks === null) {
    structuredFallback = source;
    let text;
    try {
      text = JSON.stringify(source);
    } catch {
      text = String(source);
    }
    blocks = [{ type: "text", text }];
  }
  const envelope = { content: blocks, isError: Boolean(source.isError) };
  if (source.structuredContent !== undefined) envelope.structuredContent = source.structuredContent;
  else if (structuredFallback !== undefined) envelope.structuredContent = structuredFallback;
  if (source.details !== undefined) envelope.details = source.details;
  if (source.usage !== undefined) envelope.usage = source.usage;
  if (typeof source.terminate === "boolean") envelope.terminate = source.terminate;
  if (allowHostMeta && source.nestedCalls !== undefined) envelope.nestedCalls = source.nestedCalls;
  return envelope;
}

function findExtensionTool(extension, name) {
  if (typeof name !== "string" || name.length === 0) return null;
  const exact = extension.tools.get(name);
  if (exact) return exact;
  for (const tool of extension.tools.values()) {
    if (tool.name === name) return tool;
  }
  for (const tool of extension.tools.values()) {
    if (name.endsWith(`__${tool.name}`) || name.endsWith(`.${tool.name}`)) return tool;
  }
  return null;
}

function findExtensionCommand(extension, name) {
  if (typeof name !== "string" || name.length === 0) return null;
  const direct = extension.commands.get(name);
  if (direct) return direct;
  for (const command of extension.commandList) {
    if (command.name === name) return command;
  }
  const match = /^(.*?)(?:[:#~-](\d+))$/.exec(name);
  if (match) {
    const base = match[1];
    const index = Number(match[2]);
    const matches = extension.commandList.filter((command) => command.name === base);
    if (matches.length > 0) return matches[Math.max(0, Math.min(index - 1, matches.length - 1))];
  }
  return null;
}

function commandDescriptorPayload(command) {
  return {
    name: command.name,
    description: typeof command.description === "string" ? command.description : "",
    argument_hint: typeof command.argument_hint === "string" ? command.argument_hint : "",
    completions: Array.isArray(command.completions) ? command.completions.map(String) : [],
  };
}

function normalizeCommandResult(result) {
  if (result === undefined || result === null) {
    return { action: "message", text: "" };
  }
  if (typeof result === "string") {
    return { action: "message", text: result };
  }
  if (typeof result === "object") {
    const action = result.action === "prompt" ? "prompt" : "message";
    if (typeof result.text === "string") return { action, text: result.text };
    return { action, text: JSON.stringify(result) };
  }
  return { action: "message", text: String(result) };
}

function defaultUiDocument(kind, payload, extension) {
  const safeText = (value, fallback, max = 2048) => {
    const text = typeof value === "string" ? value : fallback;
    return text.length > max ? text.slice(0, max) : text;
  };
  if (kind === "dialog") {
    return {
      version: 1,
      kind,
      id: "dlg1",
      title: safeText(payload.title, "Dialog", 256),
      text: safeText(payload.text, ""),
      children: [
        { kind: "button", id: "ok", text: "OK", focusable: true },
        { kind: "button", id: "cancel", text: "Cancel", focusable: true },
      ],
    };
  }
  if (kind === "picker") {
    return {
      version: 1,
      kind,
      id: "pick1",
      title: safeText(payload.title, "Pick", 256),
      text: safeText(payload.text, ""),
      children: [],
    };
  }
  if (kind === "renderer") {
    return {
      version: 1,
      kind,
      id: "rend1",
      renderer:
        payload.renderer && typeof payload.renderer === "object"
          ? cloneJson(payload.renderer)
          : {
              target: "tool",
              name: typeof payload.name === "string" ? payload.name : "tool",
              capability: "ui",
              operation: "render",
              extension: extension.extensionId,
            },
      children: [],
      title: "",
      text: "",
    };
  }
  if (kind === "editor") {
    return {
      version: 1,
      kind,
      id: "edit1",
      title: safeText(payload.title, "Editor", 256),
      text: safeText(payload.text, ""),
      children: [],
    };
  }
  return {
    version: 1,
    kind,
    id: "x1",
    title: safeText(payload.title, "Notice", 256),
    text: safeText(payload.text, ""),
    children: [],
  };
}

function ensureUiDocument(document, kind, payload, extension) {
  if (typeof document === "string") {
    return {
      version: 1,
      kind,
      id: "doc1",
      title: typeof payload.title === "string" ? safeUiText(payload.title, 256, "") : "",
      text: safeUiText(document, MAX_UI_CANVAS_BYTES, ""),
      children: [],
    };
  }
  if (!document || typeof document !== "object" || Array.isArray(document)) {
    return defaultUiDocument(kind, payload, extension);
  }
  const doc = { ...document };
  const textReply = document.kind === undefined && document.version === undefined
    && document.id === undefined && document.children === undefined
    && typeof document.text === "string";
  if (doc.version === undefined) doc.version = 1;
  if (typeof doc.kind !== "string" || doc.kind.length === 0) doc.kind = kind;
  if (typeof doc.id !== "string" || doc.id.length === 0) doc.id = "doc1";
  if (doc.children === undefined) doc.children = [];
  if (textReply) doc.text = safeUiText(doc.text, MAX_UI_CANVAS_BYTES, "");
  if (doc.title === undefined && typeof payload.title === "string") {
    doc.title = safeUiText(payload.title, 256, "");
  }
  if (doc.text === undefined && typeof payload.text === "string") {
    doc.text = safeUiText(payload.text, MAX_UI_CANVAS_BYTES, "");
  }
  return doc;
}

function errorMessage(error) {
  return error instanceof Error ? error.message : String(error);
}

function startHostRegistration(session, entry) {
  if (entry.sent) return entry.promise ?? Promise.resolve(false);
  entry.sent = true;
  entry.promise = session.context.registryRegister(entry.kind, entry.name, entry.definition)
    .then(() => true)
    .catch(() => false);
  return entry.promise;
}

function queueHostRegistration(extension, kind, name, definition) {
  const key = `${kind}:${name}`;
  let entry = extension.hostRegistrations.get(key);
  if (!entry) {
    entry = { kind, name, definition, sent: false, promise: null };
    extension.hostRegistrations.set(key, entry);
  } else {
    entry.definition = definition;
  }
  const session = extension.__session;
  if (!entry.sent && session && !session.closed) startHostRegistration(session, entry);
  return entry;
}

function markHostRegistrationSent(extension, kind, name, promise) {
  const key = `${kind}:${name}`;
  const entry = extension.hostRegistrations.get(key) ?? { kind, name, definition: {}, sent: true, promise: null };
  entry.sent = true;
  if (promise && typeof promise.then === "function") {
    entry.promise = promise.then(() => true, () => false);
  } else {
    entry.promise = Promise.resolve(true);
  }
  extension.hostRegistrations.set(key, entry);
}

async function flushHostRegistrations(extension, session) {
  const tasks = [];
  for (const entry of extension.hostRegistrations.values()) {
    if (!entry.sent) tasks.push(startHostRegistration(session, entry));
  }
  if (tasks.length > 0) await Promise.all(tasks);
}

function addFlagLocal(extension, name, definition) {
  const flag = normalizeFlagDefinition(name, definition);
  extension.flags.set(flag.name, flag);
  return { flag, payload: flagDefinitionPayload(flag) };
}

async function getExtensionFlag(extension, session, name) {
  const local = extension.flags.get(name);
  const fallback = local ? local.default : undefined;
  if (typeof name !== "string" || !isToken(name) || !session || session.closed) return fallback;
  try {
    const response = await session.callback("context", "flag", { name });
    if (!response.ok) return fallback;
    const parsed = parseJsonOr(response.payload, null);
    if (parsed && typeof parsed === "object" && !Array.isArray(parsed)
        && Object.prototype.hasOwnProperty.call(parsed, "value")) {
      return parsed.value;
    }
    return fallback;
  } catch {
    return fallback;
  }
}

async function getAllExtensionFlags(extension, session) {
  const output = {};
  for (const name of extension.flags.keys()) {
    output[name] = await getExtensionFlag(extension, session, name);
  }
  return output;
}

function buildRendererRegistration(target, name, renderer) {
  if (!isToken(name)) throw new Error(`invalid ${target} renderer name`);
  let entry;
  if (typeof renderer === "function") {
    entry = { kind: target, target, name, render: renderer };
  } else if (renderer && typeof renderer === "object" && !Array.isArray(renderer)) {
    const source = plainObject(renderer) ?? {};
    const hasHandler = typeof source.render === "function"
      || typeof source.handler === "function"
      || typeof source.execute === "function";
    const hasStatic = source.document !== undefined || source.doc !== undefined;
    if (hasHandler || hasStatic) {
      entry = { ...source, kind: target, target, name };
    } else {
      entry = { kind: target, target, name, document: plainObject(stripFunctions(source)) ?? {} };
    }
  } else {
    throw new TypeError(`invalid ${target} renderer`);
  }
  return {
    entry,
    hostDefinition: { target, capability: "ui", operation: target === "markdown" ? "transform" : "render" },
  };
}

function registerTypedRendererLocal(extension, target, name, renderer) {
  const built = buildRendererRegistration(target, name, renderer);
  extension.registerRenderer(built.entry);
  return built;
}

function registerTypedRenderer(extension, target, name, renderer) {
  const built = registerTypedRendererLocal(extension, target, name, renderer);
  queueHostRegistration(extension, "renderer", name, built.hostDefinition);
  return extension;
}

function parseTransformerRegistration(options, transformer) {
  let name = "markdown";
  let rawOptions = plainObject(options);
  let explicit = false;
  if (typeof options === "string" && options.length > 0) {
    name = options;
    explicit = true;
    rawOptions = {};
  } else if (plainObject(options) && typeof options.name === "string" && options.name.length > 0) {
    name = options.name;
    explicit = true;
  }
  if (!explicit && plainObject(transformer) && typeof transformer.name === "string" && transformer.name.length > 0) {
    name = transformer.name;
  }
  if (!isToken(name)) throw new Error("invalid markdown transformer name");
  return { name, options: rawOptions ?? {} };
}

function registerMarkdownTransformerLocal(extension, transformer, options = {}) {
  if (typeof transformer !== "function") {
    const source = plainObject(transformer);
    if (!source) throw new TypeError("markdown transformer must be a function or renderer object");
    const handler = source.transform ?? source.render ?? source.handler ?? source.execute;
    if (typeof handler !== "function") throw new TypeError("markdown transformer object requires a transform function");
  }
  const parsed = parseTransformerRegistration(options, transformer);
  extension.markdownTransformers.set(parsed.name, {
    name: parsed.name,
    transformer,
    options: parsed.options,
  });
  return {
    name: parsed.name,
    hostDefinition: { target: "markdown", capability: "ui", operation: "transform" },
  };
}

function emitExtensionEvent(extension, topic, data, session = extension.__session) {
  if (!isEventTopic(topic)) return Promise.resolve(false);
  const context = session ? session.context : null;
  const handlers = extension.eventHandlers.get(topic) ?? [];
  const pending = [];
  for (const handler of handlers) {
    try {
      const result = handler(data, context, { topic });
      if (result && typeof result.then === "function") {
        pending.push(Promise.resolve(result).catch(() => undefined));
      }
    } catch {
      // Local event handlers are best effort.
    }
  }
  const notifyHost = () => {
    if (!session) return Promise.resolve(true);
    if (session.closed) return Promise.resolve(false);
    try {
      return session.callback("events", "emit", { topic, data: data === undefined ? null : data })
        .then((response) => Boolean(response.ok))
        .catch(() => false);
    } catch {
      return Promise.resolve(false);
    }
  };
  if (pending.length > 0) return Promise.all(pending).then(notifyHost, notifyHost);
  return notifyHost();
}

async function dispatchLocalEvent(extension, topic, data, context) {
  const handlers = extension.eventHandlers.get(topic);
  if (!handlers || handlers.length === 0) return 0;
  for (const handler of handlers) {
    try {
      const result = handler(data, context, { topic });
      if (result && typeof result.then === "function") await result;
    } catch {
      // Local event handlers are best effort.
    }
  }
  return handlers.length;
}

function pendingNamespaceOutcome(entry) {
  return {
    name: entry.name,
    description: entry.description,
    status: entry.status,
    registered: [...entry.registered],
    error: entry.error,
  };
}

function parsePendingNamespace(namespace, ready, options) {
  let name = "";
  let description = "";
  let readyValue = ready;
  if (typeof namespace === "string") {
    name = namespace;
  } else if (plainObject(namespace)) {
    if (typeof namespace.name === "string") name = namespace.name;
    if (typeof namespace.description === "string") description = namespace.description;
    if (readyValue === undefined && namespace.ready !== undefined) readyValue = namespace.ready;
  } else {
    throw new TypeError("pending namespace requires a name or definition object");
  }
  const opts = plainObject(options) ?? {};
  if (typeof opts.description === "string") description = opts.description;
  if (!isToken(name, 64)) throw new Error("invalid pending namespace name");
  return {
    name,
    description: safeUiText(description, MAX_FLAG_TEXT_BYTES, `Pending namespace ${name}`),
    ready: readyValue,
  };
}

function settlePendingNamespace(extension, session, entry) {
  if (entry.task) return entry.task;
  entry.started = true;
  const finalize = (outcome) => {
    if (entry.deferred) {
      const deferred = entry.deferred;
      entry.deferred = null;
      deferred.resolve(outcome);
    }
    return outcome;
  };
  const run = async () => {
    try {
      await session.context.registryRegister("pending_namespace", entry.name, { description: entry.description });
    } catch (error) {
      if (!entry.error) entry.error = errorMessage(error);
    }
    let resolved;
    try {
      const readyValue = entry.ready;
      resolved = typeof readyValue === "function" ? await readyValue() : await Promise.resolve(readyValue);
    } catch (error) {
      entry.status = "rejected";
      entry.error = errorMessage(error);
      try {
        await session.context.registryUnregister("pending_namespace", entry.name);
      } catch {
        // Best-effort pending cleanup.
      }
      return finalize(pendingNamespaceOutcome(entry));
    }
    if (Array.isArray(resolved)) {
      for (const tool of resolved.slice(0, MAX_PENDING_NAMESPACE_TOOLS)) {
        if (!plainObject(tool) || !isToken(tool.name)) {
          if (!entry.error) entry.error = "invalid pending namespace tool definition";
          continue;
        }
        try {
          extension.registerTool(tool);
          await session.context.registryRegister("tool", tool.name, tool);
          if (!entry.registered.includes(tool.name)) entry.registered.push(tool.name);
        } catch (error) {
          entry.error = errorMessage(error);
        }
      }
    }
    try {
      await session.context.registryUnregister("pending_namespace", entry.name);
    } catch (error) {
      if (!entry.error) entry.error = errorMessage(error);
    }
    entry.status = "settled";
    return finalize(pendingNamespaceOutcome(entry));
  };
  entry.task = run().catch((error) => {
    entry.status = "rejected";
    entry.error = errorMessage(error);
    return finalize(pendingNamespaceOutcome(entry));
  });
  return entry.task;
}

function registerPendingNamespaceLocal(extension, namespace, ready, options, session = extension.__session) {
  const parsed = parsePendingNamespace(namespace, ready, options);
  let entry = extension.pendingNamespaces.get(parsed.name);
  if (!entry) {
    entry = {
      name: parsed.name,
      description: parsed.description,
      ready: parsed.ready,
      status: "pending",
      registered: [],
      error: null,
      started: false,
      task: null,
      deferred: null,
    };
    extension.pendingNamespaces.set(parsed.name, entry);
  } else {
    entry.description = parsed.description;
    entry.ready = parsed.ready;
    entry.status = "pending";
    entry.registered = [];
    entry.error = null;
    entry.started = false;
    entry.task = null;
  }
  if (session && !session.closed) return settlePendingNamespace(extension, session, entry);
  if (!entry.deferred) {
    const deferred = { resolve: null, promise: null };
    deferred.promise = new Promise((resolve) => {
      deferred.resolve = resolve;
    });
    entry.deferred = deferred;
  }
  return entry.deferred.promise;
}

async function flushPendingNamespaces(extension, session) {
  const tasks = [];
  for (const entry of extension.pendingNamespaces.values()) {
    if (entry.status === "pending" && !entry.started) tasks.push(settlePendingNamespace(extension, session, entry));
  }
  if (tasks.length > 0) await Promise.all(tasks);
}

function getPendingNamespacesSnapshot(extension) {
  const output = {};
  for (const [name, entry] of extension.pendingNamespaces) {
    output[name] = {
      name: entry.name,
      description: entry.description,
      status: entry.status,
      registered: [...entry.registered],
      error: entry.error,
    };
  }
  return output;
}

function normalizeComponentDocument(value, context) {
  let source = value;
  if (typeof source === "function") source = source(context);
  if (source && typeof source.then === "function") {
    return source.then((resolved) => normalizeComponentDocument(resolved, context));
  }
  if (typeof source === "string") {
    return {
      version: 1,
      kind: "component",
      id: "comp1",
      title: "",
      text: safeUiText(source, MAX_UI_CANVAS_BYTES, ""),
      children: [],
    };
  }
  let doc;
  try {
    doc = cloneJson(plainObject(source) ?? {});
  } catch {
    doc = plainObject(stripFunctions(plainObject(source) ?? {})) ?? {};
  }
  doc.version = 1;
  doc.kind = "component";
  if (!isToken(doc.id, 64)) doc.id = "comp1";
  doc.title = typeof doc.title === "string" ? safeUiText(doc.title, 256, "") : "";
  doc.text = typeof doc.text === "string" ? safeUiText(doc.text, MAX_UI_CANVAS_BYTES, "") : "";
  if (!Array.isArray(doc.children)) doc.children = [];
  return doc;
}

function isUiDocumentObject(value) {
  if (!plainObject(value)) return false;
  if (Array.isArray(value.children)) return true;
  return typeof value.kind === "string" && value.kind.length > 0;
}

function uiDocumentForNotification(value, slot, key) {
  let source = value;
  if (typeof source === "function") source = source();
  let base;
  try {
    base = cloneJson(plainObject(source) ?? {});
  } catch {
    base = plainObject(stripFunctions(plainObject(source) ?? {})) ?? {};
  }
  const doc = { ...base };
  doc.version = 1;
  if (typeof doc.kind !== "string" || doc.kind.length === 0) doc.kind = "component";
  if (doc.kind === "component") {
    doc.title = typeof doc.title === "string" ? safeUiText(doc.title, 256, "") : "";
    doc.text = typeof doc.text === "string" ? safeUiText(doc.text, MAX_UI_CANVAS_BYTES, "") : "";
  }
  if (!Array.isArray(doc.children)) doc.children = [];
  if (!isToken(doc.id, 64)) {
    doc.id = isToken(key, 64) ? key : slot === "widget" ? "widget" : slot === "header" ? "header" : "footer";
  }
  if (slot === "widget" && isToken(key, 64)) doc.id = key;
  return doc;
}

function canvasNode(rows, options = {}) {
  let text;
  if (Array.isArray(rows)) {
    text = rows.map((row) => (row === undefined || row === null ? "" : String(row))).join("\n");
  } else {
    text = rows === undefined || rows === null ? "" : String(rows);
  }
  let sanitized = "";
  for (const ch of text) {
    if (ch === "\n") {
      sanitized += ch;
      continue;
    }
    const code = ch.codePointAt(0);
    if (code < 0x20 || code === 0x7f || (code >= 0x80 && code <= 0x9f)
        || (code >= 0x202a && code <= 0x202e) || (code >= 0x2066 && code <= 0x2069)
        || code === 0x200e || code === 0x200f) {
      sanitized += " ";
      continue;
    }
    sanitized += ch;
  }
  const doc = { ...(plainObject(options) ?? {}), kind: "canvas", text: boundUtf8(sanitized, MAX_UI_CANVAS_BYTES) };
  delete doc.children;
  if (doc.focusable === true) doc.focusable = false;
  return doc;
}

function rendererMatchScore(candidate, payload) {
  const target = typeof payload.target === "string" && payload.target.length > 0 ? payload.target : null;
  const name = typeof payload.name === "string" && payload.name.length > 0 ? payload.name : null;
  const kind = typeof payload.kind === "string" && payload.kind.length > 0 ? payload.kind : null;
  let score = 0;
  if (name && typeof candidate.name === "string") {
    if (candidate.name !== name) return 0;
    score += 4;
  }
  if (target && typeof candidate.target === "string") {
    if (candidate.target !== target) return 0;
    score += 2;
  }
  if (kind && typeof candidate.kind === "string" && candidate.kind === kind) score += 1;
  return score;
}
function rendererHandlerOf(candidate) {
  if (!candidate || typeof candidate !== "object") return null;
  const handler = candidate.render ?? candidate.handler ?? candidate.execute;
  return typeof handler === "function" ? handler : null;
}

function rendererTargetOf(candidate) {
  if (!candidate || typeof candidate !== "object") return null;
  if (typeof candidate.target === "string" && RENDERER_TARGETS.includes(candidate.target)) return candidate.target;
  if (typeof candidate.kind === "string" && RENDERER_TARGETS.includes(candidate.kind)) return candidate.kind;
  return null;
}

function rendererNameOf(candidate) {
  return candidate && typeof candidate.name === "string" && isToken(candidate.name, 64) ? candidate.name : null;
}

function rendererStaticDocument(candidate) {
  if (!candidate || typeof candidate !== "object") return null;
  const raw = candidate.document !== undefined ? candidate.document : candidate.doc;
  if (!plainObject(raw)) return null;
  try {
    return plainObject(cloneJson(raw)) ?? null;
  } catch {
    return plainObject(stripFunctions(raw)) ?? null;
  }
}

function rendererDescriptor(candidate, extension) {
  const target = rendererTargetOf(candidate);
  const name = rendererNameOf(candidate);
  if (!target || !name) return null;
  const capability = typeof candidate.capability === "string" && candidate.capability.length > 0
    && candidate.capability.length <= 64
    ? candidate.capability
    : "ui";
  const operation = typeof candidate.operation === "string" && candidate.operation.length > 0
    && candidate.operation.length <= 64
    ? candidate.operation
    : target === "markdown" ? "transform" : "render";
  return {
    target,
    name,
    capability,
    operation,
    extension: typeof extension?.extensionId === "string" ? extension.extensionId : "",
  };
}

function rendererPrefetchDocument(candidate, extension, staticDoc) {
  const descriptor = rendererDescriptor(candidate, extension);
  if (!descriptor) return null;
  const base = plainObject(staticDoc) ?? {};
  const doc = { ...base, version: 1, kind: "renderer", renderer: descriptor };
  if (!isToken(doc.id, 64)) doc.id = "rend1";
  if (typeof doc.title !== "string") doc.title = "";
  if (typeof doc.text !== "string") doc.text = "";
  if (!Array.isArray(doc.children)) doc.children = [];
  return doc;
}

function markdownPrefetchDocument(name, extension) {
  if (!isToken(name, 64)) return null;
  return {
    version: 1,
    kind: "renderer",
    id: "rend1",
    title: "",
    text: "",
    children: [],
    renderer: {
      target: "markdown",
      name,
      capability: "ui",
      operation: "transform",
      extension: typeof extension?.extensionId === "string" ? extension.extensionId : "",
    },
  };
}

function rendererPrefetchHints(payload) {
  let context = payload && typeof payload === "object" ? payload.context : undefined;
  if (typeof context === "string" && context.length > 0) context = parseJsonOr(context, null);
  const source = plainObject(context);
  const target = payload && typeof payload.target === "string" && payload.target.length > 0
    ? payload.target
    : source && typeof source.target === "string" && source.target.length > 0 ? source.target : null;
  const name = payload && typeof payload.name === "string" && payload.name.length > 0
    ? payload.name
    : source && typeof source.name === "string" && source.name.length > 0 ? source.name : null;
  return { target, name };
}

function selectPrefetchRenderer(extension, payload) {
  const hints = rendererPrefetchHints(payload);
  const hasHints = Boolean(hints.target || hints.name);
  let staticChoice = null;
  let genericChoice = null;
  for (const candidate of extension.renderers) {
    if (!candidate || typeof candidate !== "object") continue;
    const target = rendererTargetOf(candidate);
    const name = rendererNameOf(candidate);
    if (hasHints) {
      if (hints.target && target !== hints.target) continue;
      if (hints.name && name !== hints.name) continue;
    }
    const staticDoc = rendererStaticDocument(candidate);
    if (staticDoc && rendererDescriptor(candidate, extension)) {
      if (!staticChoice) staticChoice = { renderer: candidate, staticDoc };
      if (!hasHints) break;
      continue;
    }
    if (candidate.kind === "renderer" && rendererHandlerOf(candidate)) {
      if (!genericChoice) genericChoice = candidate;
    }
  }
  if (staticChoice) return staticChoice;
  if (genericChoice) return { renderer: genericChoice };
  if (!hasHints || hints.target === "markdown") {
    for (const entry of extension.markdownTransformers.values()) {
      if (hints.name && entry.name !== hints.name) continue;
      if (!isToken(entry.name, 64)) continue;
      return { markdownName: entry.name };
    }
  }
  return null;
}

function createAbortSignal() {
  const listeners = new Set();
  let aborted = false;
  const signal = {
    get aborted() {
      return aborted;
    },
    reason: undefined,
    onabort: null,
    addEventListener(type, listener) {
      if (type !== "abort") return;
      if (typeof listener === "function") listeners.add(listener);
      else if (listener && typeof listener.handleEvent === "function") listeners.add(listener);
    },
    removeEventListener(type, listener) {
      if (type === "abort") listeners.delete(listener);
    },
    throwIfAborted() {
      if (aborted) {
        const error = new Error("The operation was aborted");
        error.name = "AbortError";
        throw error;
      }
    },
    dispatchEvent(event) {
      if (!event || event.type !== "abort") return true;
      for (const listener of [...listeners]) {
        try {
          if (typeof listener === "function") listener.call(signal, event);
          else if (listener && typeof listener.handleEvent === "function") listener.handleEvent(event);
        } catch {
          // Abort listeners are best effort.
        }
      }
      return true;
    },
  };
  const abort = (reason) => {
    if (aborted) return;
    aborted = true;
    signal.reason = reason;
    const event = { type: "abort", target: signal, currentTarget: signal };
    if (typeof signal.onabort === "function") {
      try {
        signal.onabort.call(signal, event);
      } catch {
        // Abort listeners are best effort.
      }
    }
    signal.dispatchEvent(event);
  };
  return { signal, abort };
}

function abortContextSignal(context, reason) {
  try {
    context?._abortSignal?.abort?.(reason);
  } catch {
    // Context abort is best effort.
  }
}

const ANSI_RESET = "\x1b[0m";
const ANSI_FG_NAMES = Object.freeze({
  black: 30, red: 31, green: 32, yellow: 33, blue: 34, magenta: 35, cyan: 36, white: 37,
  gray: 90, grey: 90, brightblack: 90, brightred: 91, brightgreen: 92, brightyellow: 93,
  brightblue: 94, brightmagenta: 95, brightcyan: 96, brightwhite: 97,
});
const ANSI_BG_NAMES = Object.freeze({
  black: 40, red: 41, green: 42, yellow: 43, blue: 44, magenta: 45, cyan: 46, white: 47,
  gray: 100, grey: 100, brightblack: 100, brightred: 101, brightgreen: 102, brightyellow: 103,
  brightblue: 104, brightmagenta: 105, brightcyan: 106, brightwhite: 107,
});

function ansiColorCode(color, colors, background) {
  let value = colors && Object.prototype.hasOwnProperty.call(colors, color) ? colors[color] : color;
  if (typeof value === "function") {
    try {
      value = value();
    } catch {
      value = undefined;
    }
  }
  const prefix = background ? "48" : "38";
  const fallback = background ? "\x1b[49m" : "\x1b[39m";
  if (typeof value === "string") {
    const trimmed = value.trim();
    if (trimmed.startsWith("\x1b[")) return trimmed;
    const hex = /^#([0-9a-fA-F]{3}|[0-9a-fA-F]{6})$/.exec(trimmed);
    if (hex) {
      const raw = hex[1].length === 3 ? hex[1].split("").map((ch) => ch + ch).join("") : hex[1];
      const r = parseInt(raw.slice(0, 2), 16);
      const g = parseInt(raw.slice(2, 4), 16);
      const b = parseInt(raw.slice(4, 6), 16);
      return `\x1b[${prefix};2;${r};${g};${b}m`;
    }
    const rgb = /^rgba?\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)/i.exec(trimmed);
    if (rgb) {
      const r = Math.max(0, Math.min(255, Number(rgb[1])));
      const g = Math.max(0, Math.min(255, Number(rgb[2])));
      const b = Math.max(0, Math.min(255, Number(rgb[3])));
      return `\x1b[${prefix};2;${r};${g};${b}m`;
    }
    const lower = trimmed.toLowerCase();
    const names = background ? ANSI_BG_NAMES : ANSI_FG_NAMES;
    if (names[lower] !== undefined) return `\x1b[${names[lower]}m`;
    if (/^\d+$/.test(trimmed)) return `\x1b[${prefix};5;${Number(trimmed)}m`;
    return fallback;
  }
  if (typeof value === "number" && Number.isFinite(value)) {
    if (value > 255) {
      const r = (value >> 16) & 255;
      const g = (value >> 8) & 255;
      const b = value & 255;
      return `\x1b[${prefix};2;${r};${g};${b}m`;
    }
    return `\x1b[${prefix};5;${value}m`;
  }
  return fallback;
}

function createThemeObject(raw) {
  const source = plainObject(raw) ?? {};
  const colors = plainObject(source.colors) ? { ...source.colors } : {};
  const name = typeof source.name === "string" ? source.name : "";
  const appearance = source.appearance === "light" ? "light" : "dark";
  const styleCodes = Object.freeze({
    bold: ["1", "22"], dim: ["2", "22"], italic: ["3", "23"], underline: ["4", "24"],
    blink: ["5", "25"], reverse: ["7", "27"], inverse: ["7", "27"], hidden: ["8", "28"],
    strikethrough: ["9", "29"],
  });
  const wrap = (open, close, text) => (text === undefined ? open : `${open}${String(text)}${close}`);
  const applyStyle = (styles, text) => {
    let tokens;
    if (Array.isArray(styles)) tokens = styles;
    else if (typeof styles === "string") tokens = styles.split(/[\s,]+/).filter(Boolean);
    else if (plainObject(styles)) tokens = Object.keys(styles).filter((key) => styles[key]);
    else tokens = [];
    const opens = [];
    const closes = [];
    for (const token of tokens) {
      if (typeof token !== "string" || token.length === 0) continue;
      const lower = token.toLowerCase();
      if (lower.startsWith("fg:")) {
        opens.push(ansiColorCode(token.slice(3), colors, false));
        closes.push("\x1b[39m");
      } else if (lower.startsWith("bg:")) {
        opens.push(ansiColorCode(token.slice(3), colors, true));
        closes.push("\x1b[49m");
      } else if (styleCodes[lower]) {
        opens.push(`\x1b[${styleCodes[lower][0]}m`);
        closes.push(`\x1b[${styleCodes[lower][1]}m`);
      }
    }
    return wrap(opens.join(""), closes.reverse().join("") || ANSI_RESET, text);
  };
  return {
    name,
    appearance,
    colors,
    fg(color, text) {
      return wrap(ansiColorCode(color, colors, false), ANSI_RESET, text);
    },
    bg(color, text) {
      return wrap(ansiColorCode(color, colors, true), ANSI_RESET, text);
    },
    bold(text) {
      return wrap("\x1b[1m", "\x1b[22m", text);
    },
    dim(text) {
      return wrap("\x1b[2m", "\x1b[22m", text);
    },
    italic(text) {
      return wrap("\x1b[3m", "\x1b[23m", text);
    },
    underline(text) {
      return wrap("\x1b[4m", "\x1b[24m", text);
    },
    strikethrough(text) {
      return wrap("\x1b[9m", "\x1b[29m", text);
    },
    reverse(text) {
      return wrap("\x1b[7m", "\x1b[27m", text);
    },
    style(styles, text) {
      return applyStyle(styles, text);
    },
    reset: ANSI_RESET,
  };
}

function interpolateSecretEnv(text) {
  return String(text)
    .replace(/\$\{([A-Za-z_][A-Za-z0-9_]*)\}/g, (_match, name) => process.env[name] ?? "")
    .replace(/\$([A-Za-z_][A-Za-z0-9_]*)/g, (_match, name) => process.env[name] ?? "");
}

function runSecretCommand(command, timeoutMs = 10000) {
  return new Promise((resolve, reject) => {
    try {
      execProcess(
        command,
        {
          shell: "/bin/sh",
          timeout: timeoutMs,
          maxBuffer: 8192,
          env: { ...process.env, PATH: process.env.PATH ?? "/usr/bin:/bin" },
        },
        (error, stdout) => {
          if (error) {
            reject(error);
            return;
          }
          const lines = String(stdout ?? "").split(/\r?\n/).map((line) => line.trim()).filter(Boolean);
          if (lines.length !== 1 || lines[0].length === 0 || lines[0].length > 4096) {
            reject(new Error("secret command must print one non-empty line"));
            return;
          }
          resolve(lines[0]);
        },
      );
    } catch (error) {
      reject(error);
    }
  });
}

async function resolveSecretValue(value, context, provider) {
  let resolved = value;
  if (typeof resolved === "function") resolved = await resolved(context, provider);
  if (resolved === undefined || resolved === null) return "";
  if (typeof resolved !== "string") return String(resolved);
  if (resolved.startsWith("!")) return await runSecretCommand(resolved.slice(1));
  if (resolved.includes("${") || /\$[A-Za-z_]/.test(resolved)) return interpolateSecretEnv(resolved);
  if (/^[A-Za-z_][A-Za-z0-9_]*$/.test(resolved) && process.env[resolved] !== undefined) return process.env[resolved];
  return resolved;
}

function providerIdFromPayload(root) {
  if (!plainObject(root)) return "";
  for (const key of ["provider", "id", "name"]) {
    if (typeof root[key] === "string" && root[key].length > 0) return root[key];
  }
  if (plainObject(root.provider) && typeof root.provider.id === "string") return root.provider.id;
  return "";
}

async function resolveProviderAuth(extension, providerId, context) {
  const definition = extension.providers.get(providerId);
  if (!definition) return null;
  const source = plainObject(definition) ?? {};
  const apiKeyRaw = source.apiKey ?? source.api_key;
  let apiKey = "";
  if (apiKeyRaw !== undefined) apiKey = await resolveSecretValue(apiKeyRaw, context, definition);
  const rawHeaders = source.headers;
  const headers = {};
  let resolvedHeaders = rawHeaders;
  if (typeof rawHeaders === "function") resolvedHeaders = await rawHeaders(context, definition);
  if (plainObject(resolvedHeaders)) {
    for (const [key, value] of Object.entries(resolvedHeaders)) {
      headers[key] = await resolveSecretValue(value, context, definition);
    }
  }
  const authHeaderRaw = source.authHeader ?? source.auth_header;
  const authHeaderEnabled = authHeaderRaw === true || (typeof authHeaderRaw === "string" && authHeaderRaw.length > 0 && authHeaderRaw !== "false");
  if (authHeaderEnabled && apiKey.length > 0) {
    const lowerKeys = Object.keys(headers).map((key) => key.toLowerCase());
    if (!lowerKeys.includes("authorization")) {
      const lower = typeof authHeaderRaw === "string" ? authHeaderRaw.toLowerCase() : "";
      if (lower && lower !== "true" && lower !== "bearer" && lower !== "authorization") {
        headers[authHeaderRaw] = apiKey;
      } else {
        headers.Authorization = `Bearer ${apiKey}`;
      }
    }
  }
  return {
    provider: providerId,
    baseUrl: typeof source.baseUrl === "string" ? source.baseUrl : "",
    api: typeof source.api === "string" ? source.api : "",
    apiKey,
    headers,
    authHeader: authHeaderEnabled,
    configured: apiKey.length > 0 || Object.keys(headers).length > 0,
  };
}

async function buildProvidersDocument(extension, context) {
  const providers = {};
  const topModels = [];
  const virtualByProvider = new Map();
  for (const model of extension.virtualModels.values()) {
    const provider = model.provider;
    if (!virtualByProvider.has(provider)) virtualByProvider.set(provider, []);
    virtualByProvider.get(provider).push(model);
  }
  for (const [id, definition] of extension.providers.entries()) {
    const source = plainObject(definition) ?? {};
    let models = Array.isArray(source.models) ? source.models : [];
    const refresh = source.refreshModels ?? source.refresh_models;
    if (typeof refresh === "function") {
      try {
        const refreshed = await refresh(
          { provider: id, baseUrl: source.baseUrl, api: source.api, models: stripFunctions(models) },
          context,
        );
        if (Array.isArray(refreshed)) models = refreshed;
        else if (plainObject(refreshed) && Array.isArray(refreshed.models)) models = refreshed.models;
      } catch {
        // Refresh failures fall back to the declared models.
      }
    }
    const merged = [];
    const seen = new Set();
    for (const model of [...models, ...(virtualByProvider.get(id) ?? [])]) {
      if (!plainObject(model)) continue;
      const key = typeof model.id === "string" ? model.id : JSON.stringify(stripFunctions(model));
      if (seen.has(key)) continue;
      seen.add(key);
      merged.push(stripFunctions(model));
    }
    const entry = {};
    if (source.baseUrl !== undefined) entry.baseUrl = source.baseUrl;
    if (source.api !== undefined) entry.api = source.api;
    entry.models = merged;
    providers[id] = entry;
  }
  for (const [providerId, models] of virtualByProvider) {
    if (extension.providers.has(providerId)) continue;
    for (const model of models) topModels.push(stripFunctions(model));
  }
  const document = { providers };
  if (topModels.length > 0) document.models = topModels;
  return document;
}

async function runProviderLogin(extension, context, payload) {
  const root = plainObject(payload) ?? {};
  const id = providerIdFromPayload(root);
  const definition = extension.providers.get(id);
  if (!definition) throw new Error(`unknown provider: ${id}`);
  const source = plainObject(definition) ?? {};
  const oauth = source.oauth;
  const handler = plainObject(oauth) && typeof oauth.login === "function"
    ? oauth.login
    : typeof oauth === "function"
      ? oauth
      : typeof source.login === "function"
        ? source.login
        : null;
  if (typeof handler !== "function") throw new Error(`provider ${id} does not support login`);
  const receiver = plainObject(oauth) && oauth.login === handler ? oauth : definition;
  let result;
  if (handler.length === 0) result = await handler.call(receiver);
  else if (handler.length === 1) result = await handler.call(receiver, context);
  else result = await handler.call(receiver, root, context, { provider: id });
  if (result === undefined || result === null) return { status: "ok", provider: id };
  if (typeof result === "string") return { status: "ok", provider: id, value: result };
  if (plainObject(result)) {
    const output = { provider: id, ...result };
    if (typeof output.ok === "boolean") delete output.ok;
    return output;
  }
  return { status: "ok", provider: id, value: result };
}

async function streamProviderResponse(session, message, extension, payload, context) {
  const root = plainObject(payload) ?? {};
  const id = providerIdFromPayload(root);
  const definition = extension.providers.get(id);
  if (!definition) throw new Error(`unknown provider: ${id}`);
  const source = plainObject(definition) ?? {};
  const handler = source.streamSimple ?? source.stream_simple ?? source.stream ?? source.complete;
  if (typeof handler !== "function") throw new Error(`provider ${id} does not implement streamSimple`);
  const modelValue = root.model ?? root.modelId ?? "";
  const model = plainObject(modelValue)
    ? stripFunctions(modelValue)
    : { id: String(modelValue ?? ""), name: String(modelValue ?? ""), provider: id };
  const requestContext = root.context ?? root.request ?? {
    messages: Array.isArray(root.messages) ? root.messages : [],
    system: root.system,
    tools: root.tools,
  };
  const options = root.options ?? root;
  const result = await handler.call(definition, model, requestContext, options, context);
  const asyncIterable = result && typeof result[Symbol.asyncIterator] === "function";
  const syncIterable = !asyncIterable && result && typeof result !== "string" && !plainObject(result)
    && typeof result[Symbol.iterator] === "function";
  if (asyncIterable || syncIterable) {
    const iterator = asyncIterable ? result[Symbol.asyncIterator]() : result[Symbol.iterator]();
    let seq = 0;
    let pending = null;
    while (true) {
      const step = await iterator.next();
      if (step.done) break;
      const text = typeof step.value === "string" ? step.value : `${JSON.stringify(step.value ?? null)}\n`;
      if (pending !== null) {
        if (!session.stream(message.id, seq, pending, false)) return RESPONSE_HANDLED;
        seq += 1;
        if (seq >= MAX_STREAM_CHUNKS - 1) break;
      }
      pending = text;
    }
    session.stream(message.id, seq, pending === null ? "" : pending, true);
    return RESPONSE_HANDLED;
  }
  return result === undefined ? "" : result;
}

function dialogOptionsPayload(options) {
  const opts = plainObject(options) ?? {};
  const payload = {};
  const timeout = opts.timeout_ms ?? opts.timeout;
  if (typeof timeout === "number" && Number.isFinite(timeout) && timeout >= 0) {
    payload.timeout_ms = Math.floor(timeout);
  }
  const blocked = opts.blocked_kind ?? opts.blockedKind;
  if (typeof blocked === "string" && blocked.length > 0) payload.blocked_kind = blocked;
  return payload;
}

function callbackTimeoutOption(options) {
  const opts = plainObject(options) ?? {};
  const timeout = opts.timeout_ms ?? opts.timeout;
  if (typeof timeout !== "number" || !Number.isFinite(timeout) || timeout <= 0) return undefined;
  return { timeoutMs: Math.max(30000, Math.floor(timeout) + 5000) };
}

function raceCallbackWithSignal(promise, signal, fallback) {
  if (!signal || typeof signal.addEventListener !== "function") return promise;
  if (signal.aborted) return Promise.resolve(typeof fallback === "function" ? fallback() : fallback);
  return new Promise((resolve, reject) => {
    let settled = false;
    const cleanup = () => {
      try {
        signal.removeEventListener("abort", onAbort);
      } catch {
        // Signal cleanup is best effort.
      }
    };
    const onAbort = () => {
      if (settled) return;
      settled = true;
      cleanup();
      resolve(typeof fallback === "function" ? fallback() : fallback);
    };
    try {
      signal.addEventListener("abort", onAbort, { once: true });
    } catch {
      // Ignore signals without event support.
    }
    promise.then(
      (value) => {
        if (settled) return;
        settled = true;
        cleanup();
        resolve(value);
      },
      (error) => {
        if (settled) return;
        settled = true;
        cleanup();
        reject(error);
      },
    );
  });
}

function abortableUiCallback(session, operation, payload, options, fallback) {
  const opts = plainObject(options) ?? {};
  const fallbackValue = () => (typeof fallback === "function" ? fallback() : fallback);
  if (opts.signal && opts.signal.aborted) return Promise.resolve(fallbackValue());
  const promise = session.callback("ui", operation, payload, callbackTimeoutOption(opts));
  if (!opts.signal || typeof opts.signal.addEventListener !== "function") {
    return promise.then(uiCallbackResult);
  }
  const marker = { __uiFallback: true };
  return raceCallbackWithSignal(promise, opts.signal, marker).then((value) => {
    if (value === marker) return fallbackValue();
    return uiCallbackResult(value);
  });
}

function normalizeCustomUiDocument(source, extension, context) {
  if (typeof source === "function") {
    return Promise.resolve(source(context)).then((value) => normalizeCustomUiDocument(value, extension, context));
  }
  if (typeof source === "string") return ensureUiDocument(source, "component", {}, extension);
  if (plainObject(source)) {
    let doc;
    try {
      doc = cloneJson(source);
    } catch {
      doc = plainObject(stripFunctions(source)) ?? {};
    }
    return ensureUiDocument(doc, "component", {}, extension);
  }
  return { version: 1, kind: "component", id: "comp1", title: "", text: "", children: [] };
}

function extractCustomDocumentValue(value) {
  if (value === undefined || value === null) return null;
  if (typeof value === "string") return { document: value };
  if (isUiDocumentObject(value)) return { document: value };
  if (plainObject(value) && value.document !== undefined) {
    const out = { document: value.document };
    if (typeof value.focus === "string") out.focus = value.focus;
    return out;
  }
  return null;
}

function hasInteractiveComponentMethods(value) {
  if (!plainObject(value)) return false;
  return typeof value.handleInput === "function"
    || typeof value.handle_input === "function"
    || typeof value.render === "function"
    || typeof value.update === "function"
    || typeof value.invalidate === "function"
    || typeof value.close === "function"
    || typeof value.requestRender === "function";
}

function normalizeInteractiveResult(result, fallback) {
  if (plainObject(result)) {
    let out;
    try {
      out = cloneJson(result);
    } catch {
      out = plainObject(stripFunctions(result)) ?? {};
    }
    if (typeof out.action !== "string" || out.action.length === 0) {
      out.action = out.cancelled === true ? "cancel" : "submit";
    }
    if (out.cancelled === undefined) out.cancelled = out.action === "cancel";
    return out;
  }
  if (typeof result === "string") return { action: "submit", value: result, cancelled: false };
  if (result === true) return { action: "submit", value: "", cancelled: false };
  if (result === false) return { action: "cancel", value: "", cancelled: true };
  return fallback;
}

async function runInteractiveCustomUi({ session, ctx, extension, source, wrapper, merged }) {
  const state = { document: null, focus: "", width: 80 };
  let sessionId = "";
  let seq = 0;
  let closed = false;
  let closedResult = null;
  let pendingRender = false;
  let pendingClose = false;
  let pendingCloseResult = null;
  let handler = null;
  const timeoutValue = merged.timeout_ms ?? merged.timeout ?? wrapper.timeout_ms ?? wrapper.timeout;
  const timeoutMs = typeof timeoutValue === "number" && Number.isFinite(timeoutValue) && timeoutValue > 0
    ? Math.floor(timeoutValue)
    : 0;
  const pollValue = merged.poll_ms ?? merged.pollMs ?? wrapper.poll_ms ?? wrapper.pollMs;
  const pollMs = typeof pollValue === "number" && Number.isFinite(pollValue) && pollValue > 0
    ? Math.min(1000, Math.max(1, Math.floor(pollValue)))
    : 200;
  const signal = merged.signal;
  const callbackTimeout = Math.max(30000, pollMs + 5000);
  const cancelResult = () => ({ action: "cancel", cancelled: true, value: "", focus: state.focus || "" });

  async function resolveDocument(extra) {
    let docSource = extra && extra.document !== undefined ? extra.document : undefined;
    let focus = extra && typeof extra.focus === "string" ? extra.focus : undefined;
    if (handler) {
      if (typeof handler.invalidate === "function") {
        try { await handler.invalidate(); } catch {}
      }
      if (typeof handler.render === "function") {
        const rendered = await handler.render(state.width);
        const extracted = extractCustomDocumentValue(rendered);
        if (extracted) {
          docSource = extracted.document;
          if (extracted.focus !== undefined) focus = extracted.focus;
        } else if (docSource === undefined && rendered !== undefined && rendered !== null) {
          docSource = rendered;
        }
      }
      if (docSource === undefined && handler.document !== undefined) {
        const extracted = extractCustomDocumentValue(handler.document);
        if (extracted) {
          docSource = extracted.document;
          if (extracted.focus !== undefined) focus = extracted.focus;
        }
      }
    }
    if (docSource === undefined) docSource = state.document;
    const normalized = await normalizeCustomUiDocument(docSource, extension, ctx);
    state.document = normalized;
    if (typeof focus === "string" && focus.length > 0) state.focus = focus;
    const bounds = plainObject(normalized) ? plainObject(normalized.bounds) : null;
    if (bounds && typeof bounds.width === "number" && bounds.width > 0) {
      state.width = Math.max(20, Math.floor(bounds.width));
    }
    return { document: normalized, focus: state.focus };
  }

  async function sendUpdate(payload) {
    if (!sessionId) return false;
    try {
      await session.callback("ui", "custom_update", payload, { timeoutMs: callbackTimeout });
      return true;
    } catch {
      return false;
    }
  }

  async function pushUpdate(extra) {
    if (closed || !sessionId) return;
    const resolved = await resolveDocument(extra);
    if (closed || !sessionId) return;
    const payload = { session: sessionId, document: resolved.document };
    if (typeof resolved.focus === "string" && resolved.focus.length > 0) payload.focus = resolved.focus;
    await sendUpdate(payload);
  }

  async function close(result) {
    if (closed) return;
    closed = true;
    closedResult = normalizeInteractiveResult(result, cancelResult());
    if (!sessionId) {
      pendingClose = true;
      pendingCloseResult = closedResult;
      return;
    }
    await sendUpdate({ session: sessionId, close: true, result: closedResult });
  }

  const controller = {
    requestRender() {
      if (closed) return Promise.resolve();
      if (!sessionId) {
        pendingRender = true;
        return Promise.resolve();
      }
      return pushUpdate().catch(() => {});
    },
    close,
  };

  const initEvent = {
    kind: "init",
    document: null,
    focus: "",
    requestRender: controller.requestRender,
    close: controller.close,
  };
  let result = source;
  if (typeof source === "function") result = await source(initEvent, ctx, merged);
  if (result && typeof result.then === "function") result = await result;
  let resultWrapper = {};
  if (plainObject(result) && !isUiDocumentObject(result)
    && ("document" in result || "overlay" in result || "overlay_options" in result || "overlayOptions" in result)) {
    resultWrapper = { ...result };
    if (result.document !== undefined) result = result.document;
    else result = undefined;
  }
  if (hasInteractiveComponentMethods(result)) handler = result;
  else if (hasInteractiveComponentMethods(resultWrapper)) handler = resultWrapper;
  let initialDocSource = undefined;
  if (isUiDocumentObject(result)) initialDocSource = result;
  else if (typeof result === "string") initialDocSource = result;
  else if (handler) {
    if (handler.document !== undefined) {
      const extracted = extractCustomDocumentValue(handler.document);
      initialDocSource = extracted ? extracted.document : handler.document;
    } else if (typeof handler.render === "function") {
      const rendered = await handler.render(state.width);
      const extracted = extractCustomDocumentValue(rendered);
      if (extracted) {
        initialDocSource = extracted.document;
        if (typeof extracted.focus === "string") state.focus = extracted.focus;
      }
    }
  }
  if (initialDocSource === undefined) {
    initialDocSource = { version: 1, kind: "component", id: "comp1", title: "", text: "", children: [] };
  }
  const initialDoc = await normalizeCustomUiDocument(initialDocSource, extension, ctx);
  state.document = initialDoc;
  const bounds = plainObject(initialDoc) ? plainObject(initialDoc.bounds) : null;
  if (bounds && typeof bounds.width === "number" && bounds.width > 0) {
    state.width = Math.max(20, Math.floor(bounds.width));
  }
  if (handler) {
    if (typeof handler.requestRender !== "function") {
      try { handler.requestRender = controller.requestRender; } catch {}
    }
    if (typeof handler.close !== "function") {
      try { handler.close = controller.close; } catch {}
    }
  }
  const overlay = merged.overlay ?? wrapper.overlay ?? resultWrapper.overlay;
  const overlayOptions = merged.overlay_options ?? merged.overlayOptions
    ?? wrapper.overlay_options ?? wrapper.overlayOptions
    ?? resultWrapper.overlay_options ?? resultWrapper.overlayOptions;
  const payload = { document: initialDoc, interactive: true };
  if (overlay !== undefined) payload.overlay = overlay;
  if (overlayOptions !== undefined) payload.overlay_options = overlayOptions;
  if (timeoutMs > 0) payload.timeout_ms = timeoutMs;
  const blocked = merged.blocked_kind ?? merged.blockedKind ?? wrapper.blocked_kind ?? wrapper.blockedKind;
  if (typeof blocked === "string" && blocked.length > 0) payload.blocked_kind = blocked;
  const response = await session.callback("ui", "custom", payload, callbackTimeoutOption(merged));
  if (!response.ok) throw new Error(response.error || "extension UI callback failed");
  const parsed = parseJsonOr(response.payload, undefined);
  if (!(plainObject(parsed) && typeof parsed.session === "string" && parsed.session.length > 0)) {
    return uiCallbackResult(response);
  }
  sessionId = parsed.session;
  if (pendingClose) {
    await sendUpdate({ session: sessionId, close: true, result: pendingCloseResult });
    return closedResult;
  }
  if (pendingRender) {
    pendingRender = false;
    await pushUpdate();
  }

  async function dispatch(event) {
    if (typeof event.focus === "string" && event.focus.length > 0) state.focus = event.focus;
    if (handler) {
      if (typeof handler.update === "function") await handler.update(event);
      const inputFn = typeof handler.handleInput === "function"
        ? handler.handleInput
        : typeof handler.handle_input === "function"
          ? handler.handle_input
          : null;
      if (inputFn) {
        const keyText = event.kind === "paste"
          ? String(event.key ?? event.text ?? "")
          : String(event.key ?? "");
        const handled = await inputFn.call(handler, keyText, event);
        if (handled !== undefined && handled !== null) {
          if (plainObject(handled)) {
            if (handled.close === true || handled.done === true) {
              await close(handled.result !== undefined ? handled.result : handled);
              return;
            }
            if (typeof handled.action === "string" && (handled.cancelled !== undefined || handled.value !== undefined)) {
              await close(handled);
              return;
            }
            const extracted = extractCustomDocumentValue(handled);
            if (extracted) {
              state.document = await normalizeCustomUiDocument(extracted.document, extension, ctx);
              if (typeof extracted.focus === "string" && extracted.focus.length > 0) state.focus = extracted.focus;
            }
          }
        }
      }
      if (closed) return;
      await pushUpdate();
      return;
    }
    if (event.kind === "key") {
      const key = String(event.key ?? "");
      if (key === "escape") {
        await close(cancelResult());
        return;
      }
      if (key === "enter") {
        await close({ action: "submit", value: state.focus || "", focus: state.focus || "", cancelled: false });
        return;
      }
    }
  }

  const deadline = timeoutMs > 0 ? Date.now() + timeoutMs : 0;
  const aborted = () => Boolean(signal && signal.aborted);
  while (!closed) {
    if (aborted() || (deadline > 0 && Date.now() >= deadline)) {
      await close(cancelResult());
      break;
    }
    let eventResponse;
    try {
      eventResponse = await session.callback("ui", "custom_event", {
        session: sessionId,
        seq,
        timeout_ms: pollMs,
      }, { timeoutMs: callbackTimeout });
    } catch {
      await close(cancelResult());
      break;
    }
    if (!eventResponse || !eventResponse.ok) {
      await close(cancelResult());
      break;
    }
    const event = parseJsonOr(eventResponse.payload, {}) ?? {};
    if (event.kind === "timeout") continue;
    seq += 1;
    if (event.kind === "close" || event.kind === "cancelled") {
      closed = true;
      closedResult = normalizeInteractiveResult(event.result, cancelResult());
      break;
    }
    if (event.kind === "init") {
      const extracted = extractCustomDocumentValue(event.document !== undefined ? event.document : event);
      if (extracted) {
        state.document = await normalizeCustomUiDocument(extracted.document, extension, ctx);
        if (typeof extracted.focus === "string" && extracted.focus.length > 0) state.focus = extracted.focus;
        await pushUpdate();
      }
      continue;
    }
    await dispatch(event);
  }
  return closedResult ?? cancelResult();
}

function waitPayloadFrom(options) {
  const opts = plainObject(options) ?? {};
  const wait = opts.wait_ms ?? opts.waitMs;
  if (typeof wait !== "number" || !Number.isFinite(wait) || wait < 0) return {};
  return { wait_ms: Math.min(Math.floor(wait), MAX_ACTION_WAIT_MS) };
}

function buildMessagePayload(message, options = {}) {
  const opts = plainObject(options) ?? {};
  let body = {};
  if (typeof message === "string") body.content = message;
  else if (Array.isArray(message)) body.content = message;
  else if (plainObject(message)) {
    body = { ...message };
    if (body.content === undefined && typeof body.text === "string") {
      body.content = body.text;
      delete body.text;
    }
  } else {
    body.content = String(message ?? "");
  }
  for (const key of ["deliverAs", "triggerTurn", "display", "details", "customType", "expandPromptTemplates", "images"]) {
    if (opts[key] !== undefined) body[key] = opts[key];
  }
  const wait = waitPayloadFrom(opts);
  if (wait.wait_ms !== undefined) body.wait_ms = wait.wait_ms;
  return body;
}

function requireExtensionSession(extension) {
  const session = extension.__session;
  if (!session || session.closed) throw new Error("extension session is not active");
  return session;
}

function extensionActionInvoke(extension, operation, payload = {}) {
  const session = requireExtensionSession(extension);
  return session.context.action(operation, payload);
}

function actionSucceeded(response) {
  if (!response || typeof response !== "object") return false;
  if (response.status === "ok") {
    if (response.result === false) return false;
    if (plainObject(response.result) && response.result.success === false) return false;
    return true;
  }
  if (response.status === "queued") return true;
  return false;
}

async function extensionExec(extension, command, args = [], options = {}) {
  const session = requireExtensionSession(extension);
  let commandText = command;
  let argList = args;
  let opts = options;
  if (Array.isArray(command)) {
    commandText = command[0];
    argList = command.slice(1);
    if (plainObject(args)) opts = args;
  } else if (plainObject(args)) {
    opts = args;
    argList = [];
  }
  if (typeof argList === "string") argList = [argList];
  if (!Array.isArray(argList)) argList = [];
  const source = plainObject(opts) ?? {};
  const payload = { command: String(commandText ?? ""), args: argList.map(String) };
  if (typeof source.cwd === "string" && source.cwd.length > 0) payload.cwd = source.cwd;
  const timeout = source.timeout_ms ?? source.timeout;
  if (typeof timeout === "number" && Number.isFinite(timeout) && timeout > 0) {
    payload.timeout_ms = Math.max(1, Math.min(60000, Math.floor(timeout)));
  }
  const maxBuffer = source.max_buffer ?? source.maxBuffer;
  if (typeof maxBuffer === "number" && Number.isFinite(maxBuffer) && maxBuffer > 0) {
    payload.max_buffer = Math.max(1, Math.min(1048576, Math.floor(maxBuffer)));
  }
  const abortedResult = { stdout: "", stderr: "aborted", code: 130, killed: true, truncated: false };
  if (source.signal && source.signal.aborted) return abortedResult;
  const timeoutOption = payload.timeout_ms ? { timeoutMs: Math.max(30000, payload.timeout_ms + 5000) } : undefined;
  const call = session.callback("context", "process.exec", payload, timeoutOption);
  const response = await raceCallbackWithSignal(call, source.signal, { ok: false, aborted: true });
  if (response && response.aborted === true) return abortedResult;
  if (!response.ok) throw new Error(response.error || "process.exec failed");
  const parsed = parseJsonOr(response.payload, undefined);
  const result = plainObject(parsed) ?? {};
  return {
    stdout: typeof result.stdout === "string" ? result.stdout : "",
    stderr: typeof result.stderr === "string" ? result.stderr : "",
    code: typeof result.code === "number" ? result.code : 0,
    killed: Boolean(result.killed),
    truncated: Boolean(result.truncated),
  };
}

function callbackJson(session, capability, operation, payload = {}, options) {
  return session.callback(capability, operation, payload, options).then((response) => {
    if (!response.ok) throw new Error(response.error || `${capability}/${operation} failed`);
    const parsed = parseJsonOr(response.payload, undefined);
    return parsed === undefined ? response.payload : parsed;
  });
}

function modelRequestPayload(args) {
  if (args.length === 1 && plainObject(args[0])) return stripFunctions(args[0]);
  const first = args[0];
  if (typeof first === "string" || typeof first === "number") {
    const payload = { model: String(first) };
    if (args[1] !== undefined) payload.messages = stripFunctions(args[1]);
    if (args[2] !== undefined) payload.options = stripFunctions(args[2]);
    return payload;
  }
  if (plainObject(first)) {
    const payload = { model: stripFunctions(first) };
    if (args[1] !== undefined) payload.messages = stripFunctions(args[1]);
    if (args[2] !== undefined) payload.options = stripFunctions(args[2]);
    return payload;
  }
  return {};
}

function toolRendererResultToDocument(result, payload, context, meta) {
  if (result === undefined || result === null) return null;
  if (typeof result === "function") {
    return Promise.resolve(result(payload, context, meta)).then((value) => toolRendererResultToDocument(value, payload, context, meta));
  }
  if (typeof result === "string") return result;
  if (!plainObject(result)) return null;
  const handler = result.render ?? result.handler ?? result.execute;
  if (typeof handler === "function") return Promise.resolve(handler(payload, context, meta));
  if (result.document !== undefined) return cloneJsonSafe(result.document) ?? result.document;
  if (result.doc !== undefined) return cloneJsonSafe(result.doc) ?? result.doc;
  if (isUiDocumentObject(result)) return result;
  return null;
}

async function resolveToolRenderer(extension, toolName, payload, context, meta) {
  if (!Array.isArray(extension.toolRenderers) || extension.toolRenderers.length === 0) return null;
  const invoke = async (index, name) => {
    if (index < 0) return null;
    const resolver = extension.toolRenderers[index];
    const next = (nextName) => invoke(index - 1, typeof nextName === "string" && nextName.length > 0 ? nextName : name);
    try {
      return await resolver(typeof name === "string" ? name : toolName, next);
    } catch {
      return null;
    }
  };
  const result = await invoke(extension.toolRenderers.length - 1, toolName);
  return toolRendererResultToDocument(result, payload, context, meta);
}

function autocompleteLines(payload) {
  if (Array.isArray(payload?.lines)) return payload.lines.map(String);
  if (typeof payload?.lines === "string") return payload.lines.split("\n");
  return [];
}

function autocompleteCursor(payload) {
  const lines = autocompleteLines(payload);
  const line = Number.isInteger(payload?.line) ? payload.line : Number.isInteger(payload?.cursorLine) ? payload.cursorLine : 0;
  const col = Number.isInteger(payload?.col) ? payload.col : Number.isInteger(payload?.cursorCol) ? payload.cursorCol : 0;
  return { lines, line, col };
}

function autocompletePrefix(lines, line, col) {
  const text = typeof lines[line] === "string" ? lines[line] : "";
  return text.slice(0, Math.max(0, Math.min(col, text.length)));
}

async function dispatchAutocomplete(extension, payload, context) {
  const { lines, line, col } = autocompleteCursor(payload);
  for (let index = extension.autocompleteProviders.length - 1; index >= 0; index -= 1) {
    const provider = extension.autocompleteProviders[index]?.provider;
    if (!provider) continue;
    const handler = typeof provider === "function"
      ? provider
      : provider.getSuggestions ?? provider.autocomplete ?? provider.getCompletions ?? provider.complete;
    if (typeof handler !== "function") continue;
    let result;
    try {
      result = await handler.call(typeof provider === "function" ? undefined : provider, lines, line, col, context);
    } catch {
      continue;
    }
    if (result === null || result === undefined) continue;
    let items;
    let prefix;
    if (Array.isArray(result)) {
      items = result;
    } else if (plainObject(result)) {
      items = Array.isArray(result.items) ? result.items : Array.isArray(result.completions) ? result.completions : null;
      if (typeof result.prefix === "string") prefix = result.prefix;
    }
    if (!Array.isArray(items)) continue;
    return { prefix: prefix !== undefined ? prefix : autocompletePrefix(lines, line, col), items };
  }
  return null;
}

async function dispatchApplyCompletion(extension, payload, context) {
  const { lines, line, col } = autocompleteCursor(payload);
  const item = payload?.item;
  const prefix = typeof payload?.prefix === "string" ? payload.prefix : "";
  for (let index = extension.autocompleteProviders.length - 1; index >= 0; index -= 1) {
    const provider = extension.autocompleteProviders[index]?.provider;
    if (!provider) continue;
    const handler = provider.applyCompletion ?? provider.apply ?? provider.applyCompletionItem;
    if (typeof handler !== "function") continue;
    let result;
    try {
      result = await handler.call(provider, lines, line, col, item, prefix, context);
    } catch {
      continue;
    }
    if (result === null || result === undefined) continue;
    if (Array.isArray(result) && result.length >= 3) {
      return { lines: result[0], line: result[1], col: result[2] };
    }
    if (plainObject(result) && Array.isArray(result.lines)) {
      return {
        lines: result.lines,
        line: Number.isInteger(result.line) ? result.line : line,
        col: Number.isInteger(result.col) ? result.col : col,
      };
    }
    if (plainObject(result) && typeof result.text === "string") {
      const nextLines = lines.slice();
      nextLines[line] = result.text;
      return { lines: nextLines, line, col: Number.isInteger(result.col) ? result.col : col };
    }
  }
  return { lines, line, col };
}

async function dispatchShouldTriggerFileCompletion(extension, payload, context) {
  const { lines, line, col } = autocompleteCursor(payload);
  for (let index = extension.autocompleteProviders.length - 1; index >= 0; index -= 1) {
    const provider = extension.autocompleteProviders[index]?.provider;
    if (!provider) continue;
    const handler = provider.shouldTriggerFileCompletion ?? provider.shouldTrigger;
    if (typeof handler !== "function") continue;
    let result;
    try {
      result = await handler.call(provider, lines, line, col, context);
    } catch {
      continue;
    }
    if (typeof result === "boolean") return { bool: result };
    if (plainObject(result)) {
      if (typeof result.bool === "boolean") return { bool: result.bool };
      if (typeof result.trigger === "boolean") return { bool: result.trigger };
    }
  }
  return { bool: true };
}

export function createExtensionState() {
  const extension = {
    __harnessExtension: true,
    extensionId: "",
    capabilities: [],
    explicitCapabilities: false,
    tools: new Map(),
    commands: new Map(),
    commandList: [],
    providers: new Map(),
    mcpServers: [],
    renderers: [],
    toolRenderers: [],
    shortcuts: [],
    virtualModels: new Map(),
    autocompleteProviders: [],
    terminalInputHandlers: [],
    hooks: new Map(),
    tickHandlers: [],
    customHandlers: new Map(),
    flags: new Map(),
    eventHandlers: new Map(),
    markdownTransformers: new Map(),
    pendingNamespaces: new Map(),
    hostRegistrations: new Map(),
    __session: null,
  };

  extension.on = (event, handler) => {
    const events = Array.isArray(event) ? event : [event];
    const handlers = Array.isArray(handler) ? handler : [handler];
    if (handlers.length === 0 || handlers.some((item) => typeof item !== "function")) {
      throw new TypeError("extension event handler must be a function");
    }
    const registrations = [];
    for (const item of events) {
      const key = normalizeEventName(item);
      if (!extension.hooks.has(key)) extension.hooks.set(key, []);
      const list = extension.hooks.get(key);
      for (const fn of handlers) {
        list.push(fn);
        registrations.push([key, fn]);
      }
    }
    let active = true;
    const unsubscribe = () => {
      if (!active) return;
      active = false;
      for (const [key, fn] of registrations) {
        const list = extension.hooks.get(key);
        if (!list) continue;
        const index = list.indexOf(fn);
        if (index >= 0) list.splice(index, 1);
        if (list.length === 0) extension.hooks.delete(key);
      }
      registrations.length = 0;
    };
    Object.setPrototypeOf(unsubscribe, extension);
    return unsubscribe;
  };

  extension.onTick = (handler) => {
    if (typeof handler !== "function") throw new TypeError("tick handler must be a function");
    extension.tickHandlers.push(handler);
    return extension;
  };

  extension.handle = (route, handler) => {
    if (typeof route !== "string" || typeof handler !== "function") {
      throw new TypeError("custom handler requires a route string and function");
    }
    const key = route.includes("/") ? route : route.replace(/\./g, "/");
    extension.customHandlers.set(key, handler);
    return extension;
  };

  extension.registerTool = (nameOrDefinition, maybeExecute) => {
    const definition = normalizeToolDefinition(nameOrDefinition, maybeExecute);
    extension.tools.set(definition.name, definition);
    return extension;
  };

  extension.registerCommand = (nameOrDefinition, maybeDefinition) => {
    let definition;
    if (typeof nameOrDefinition === "string") {
      definition =
        typeof maybeDefinition === "function"
          ? { name: nameOrDefinition, handler: maybeDefinition }
          : { name: nameOrDefinition, ...(maybeDefinition && typeof maybeDefinition === "object" ? maybeDefinition : {}) };
    } else if (nameOrDefinition && typeof nameOrDefinition === "object") {
      definition = { ...nameOrDefinition };
    } else {
      throw new TypeError("invalid command definition");
    }
    const name = definition.name ?? definition.command;
    if (!isToken(name)) throw new Error("invalid extension command name");
    definition.name = name;
    if (typeof definition.description !== "string") definition.description = "";
    if (definition.argumentHint !== undefined && definition.argument_hint === undefined) {
      definition.argument_hint = definition.argumentHint;
    }
    if (typeof definition.argument_hint !== "string") definition.argument_hint = "";
    if (!Array.isArray(definition.completions)) {
      definition.completions = Array.isArray(definition.argumentCompletions)
        ? definition.argumentCompletions.slice()
        : [];
    }
    if (typeof definition.getArgumentCompletions !== "function") {
      const alias = definition.get_argument_completions ?? definition.argumentCompletions;
      if (typeof alias === "function") definition.getArgumentCompletions = alias;
    }
    extension.commandList.push(definition);
    extension.commands.set(name, definition);
    return extension;
  };

  extension.registerProvider = (idOrDefinition, maybeDefinition) => {
    let id;
    let definition;
    if (typeof idOrDefinition === "string") {
      id = idOrDefinition;
      definition = maybeDefinition && typeof maybeDefinition === "object" ? { ...maybeDefinition } : {};
    } else if (idOrDefinition && typeof idOrDefinition === "object") {
      definition = { ...idOrDefinition };
      id = definition.id ?? definition.name ?? definition.provider;
    } else {
      throw new TypeError("invalid provider definition");
    }
    if (!isToken(id, 128)) throw new Error("invalid extension provider id");
    extension.providers.set(id, definition);
    return extension;
  };

  extension.registerMcpServer = (definition) => {
    if (!definition || typeof definition !== "object") {
      throw new TypeError("invalid MCP server definition");
    }
    const entry = { ...definition };
    if (!isToken(entry.name, 128)) throw new Error("invalid MCP server name");
    const index = extension.mcpServers.findIndex((server) => server.name === entry.name);
    if (index >= 0) extension.mcpServers[index] = entry;
    else extension.mcpServers.push(entry);
    const session = extension.__session;
    if (session && !session.closed) session.notify("mcp.register", mcpDeclarationPayload(entry));
    return extension;
  };

  extension.registerRenderer = (definition) => {
    if (!definition || typeof definition !== "object") {
      throw new TypeError("invalid renderer definition");
    }
    const entry = { ...definition };
    if (typeof entry.kind !== "string") entry.kind = typeof entry.target === "string" ? entry.target : "renderer";
    extension.renderers.push(entry);
    return extension;
  };

  extension.events = {
    on: (topic, handler) => {
      if (!isEventTopic(topic)) throw new Error("invalid event topic");
      const handlers = Array.isArray(handler) ? handler : [handler];
      if (handlers.length === 0 || handlers.some((item) => typeof item !== "function")) {
        throw new TypeError("event handler must be a function");
      }
      if (!extension.eventHandlers.has(topic)) extension.eventHandlers.set(topic, []);
      extension.eventHandlers.get(topic).push(...handlers);
      return extension.events;
    },
    emit: (topic, data) => emitExtensionEvent(extension, topic, data),
  };
  extension.onEvent = extension.events.on;
  extension.emitEvent = extension.events.emit;

  extension.registerFlag = (name, definition) => {
    const { flag, payload } = addFlagLocal(extension, name, definition);
    queueHostRegistration(extension, "flag", flag.name, payload);
    return extension;
  };
  extension.getFlag = (name) => getExtensionFlag(extension, extension.__session, name);
  extension.getAllFlags = () => getAllExtensionFlags(extension, extension.__session);

  extension.registerMessageRenderer = (customType, renderer) =>
    registerTypedRenderer(extension, "message", customType, renderer);
  extension.registerEntryRenderer = (customType, renderer) =>
    registerTypedRenderer(extension, "entry", customType, renderer);
  extension.registerComponent = (name, renderer) =>
    registerTypedRenderer(extension, "component", name, renderer);
  extension.registerMarkdownTransformer = (transformer, options = {}) => {
    const registered = registerMarkdownTransformerLocal(extension, transformer, options);
    queueHostRegistration(extension, "renderer", registered.name, registered.hostDefinition);
    return extension;
  };
  extension.registerPendingNamespace = (namespace, ready, options) =>
    registerPendingNamespaceLocal(extension, namespace, ready, options);
  extension.getPendingNamespaces = () => getPendingNamespacesSnapshot(extension);

  extension.registerShortcut = (definition) => {
    if (!definition || typeof definition !== "object") {
      throw new TypeError("invalid shortcut definition");
    }
    const entry = { ...definition };
    extension.shortcuts.push(entry);
    const name = entry.name ?? entry.id ?? entry.chord;
    if (isToken(name, 128)) queueHostRegistration(extension, "shortcut", name, registryShortcutPayload(entry));
    return extension;
  };

  extension.registerToolRenderer = (resolver) => {
    if (typeof resolver !== "function") throw new TypeError("tool renderer resolver must be a function");
    extension.toolRenderers.push(resolver);
    return extension;
  };

  extension.unregisterProvider = async (id) => {
    if (!isToken(id, 128)) throw new Error("invalid extension provider id");
    extension.providers.delete(id);
    const session = extension.__session;
    if (!session || session.closed) return false;
    try {
      const response = await session.callback("providers", "unregister", { name: id });
      return Boolean(response.ok);
    } catch {
      return false;
    }
  };

  extension.registerVirtualModel = (definitionOrId, maybeDefinition) => {
    let definition;
    if (typeof definitionOrId === "string") {
      definition = { id: definitionOrId, ...(plainObject(maybeDefinition) ?? {}) };
    } else if (plainObject(definitionOrId)) {
      definition = { ...definitionOrId };
    } else {
      throw new TypeError("invalid virtual model definition");
    }
    const id = definition.id ?? definition.model ?? definition.name;
    if (!isToken(id, 128)) throw new Error("invalid virtual model id");
    const provider = definition.provider ?? definition.providerId ?? definition.provider_id ?? extension.extensionId ?? "virtual";
    if (!isToken(provider, 128)) throw new Error("invalid virtual model provider");
    const model = { ...stripFunctions(definition), id, provider, type: "virtual" };
    if (typeof model.name !== "string" || model.name.length === 0) model.name = id;
    extension.virtualModels.set(`${provider}:${id}`, model);
    const providerDefinition = extension.providers.get(provider);
    if (providerDefinition) {
      if (!Array.isArray(providerDefinition.models)) providerDefinition.models = [];
      const index = providerDefinition.models.findIndex((item) => plainObject(item) && (item.id === id || item.model === id));
      if (index >= 0) providerDefinition.models[index] = model;
      else providerDefinition.models.push(model);
    }
    return extension;
  };

  extension.unregisterVirtualModel = (definitionOrId, maybeId) => {
    let provider;
    let id;
    if (typeof definitionOrId === "string") {
      if (typeof maybeId === "string") {
        provider = definitionOrId;
        id = maybeId;
      } else {
        id = definitionOrId;
      }
    } else if (plainObject(definitionOrId)) {
      provider = definitionOrId.provider ?? definitionOrId.providerId;
      id = definitionOrId.id ?? definitionOrId.model;
    }
    if (typeof id !== "string" || id.length === 0) return false;
    let removed = false;
    for (const [key, model] of extension.virtualModels) {
      if (model.id !== id) continue;
      if (provider && model.provider !== provider) continue;
      extension.virtualModels.delete(key);
      removed = true;
      const providerDefinition = extension.providers.get(model.provider);
      if (providerDefinition && Array.isArray(providerDefinition.models)) {
        providerDefinition.models = providerDefinition.models.filter(
          (item) => !(plainObject(item) && (item.id === id || item.model === id)),
        );
      }
    }
    return removed;
  };

  extension.unregisterMcpServer = (name) => {
    if (!isToken(name, 128)) throw new Error("invalid MCP server name");
    const before = extension.mcpServers.length;
    extension.mcpServers = extension.mcpServers.filter((server) => server.name !== name);
    const removed = extension.mcpServers.length !== before;
    const session = extension.__session;
    if (session && !session.closed) session.notify("mcp.unregister", { name });
    return removed;
  };

  extension.getMcpServers = async () => {
    const session = extension.__session;
    if (session && !session.closed) {
      try {
        const parsed = await callbackJson(session, "mcp", "getMcpServers", {});
        if (Array.isArray(parsed)) return parsed;
        if (plainObject(parsed) && Array.isArray(parsed.servers)) return parsed.servers;
      } catch {
        // Fall back to locally declared servers.
      }
    }
    return extension.mcpServers.map((server) => stripFunctions(server));
  };

  extension.getCommands = () => extension.commandList.map(commandDescriptorPayload);

  extension.sendMessage = (message, options = {}) =>
    extensionActionInvoke(extension, "session.message", buildMessagePayload(message, options));

  extension.sendUserMessage = (content, options = {}) => {
    const opts = plainObject(options) ?? {};
    const payload = buildMessagePayload(content, {
      ...opts,
      expandPromptTemplates: opts.expandPromptTemplates ?? false,
    });
    return extensionActionInvoke(extension, "session.message", payload);
  };

  extension.appendEntry = (customType, data) => {
    let payload;
    if (plainObject(customType) && data === undefined) {
      payload = { type: customType.type ?? customType.customType, data: customType.data };
    } else {
      payload = { type: String(customType ?? ""), data: data === undefined ? null : data };
    }
    return extensionActionInvoke(extension, "session.appendEntry", payload);
  };

  extension.appendUsage = (record = {}) =>
    extensionActionInvoke(extension, "session.appendUsage", plainObject(record) ?? {});

  extension.setSessionName = (name, options = {}) =>
    extensionActionInvoke(extension, "session.setName", {
      name: String(name ?? ""),
      ...waitPayloadFrom(options),
    });

  extension.getSessionName = async () => {
    const session = requireExtensionSession(extension);
    const parsed = await callbackJson(session, "session", "getSessionName", {});
    if (typeof parsed === "string") return parsed;
    if (plainObject(parsed)) return parsed.sessionName ?? parsed.name ?? "";
    return "";
  };

  extension.setLabel = (entryId, label, options = {}) => {
    let payload;
    if (plainObject(entryId) && label === undefined) {
      payload = { ...entryId };
    } else {
      payload = { entry: String(entryId ?? "") };
      if (label !== undefined) payload.label = String(label);
      Object.assign(payload, waitPayloadFrom(options));
    }
    return extensionActionInvoke(extension, "session.label", payload);
  };

  extension.exec = (command, args = [], options = {}) => extensionExec(extension, command, args, options);

  extension.getActiveTools = async () => {
    const session = requireExtensionSession(extension);
    const parsed = await callbackJson(session, "tools", "getActiveTools", {});
    if (Array.isArray(parsed)) return parsed;
    if (plainObject(parsed) && Array.isArray(parsed.tools)) return parsed.tools;
    return [];
  };

  extension.getAllTools = async () => {
    const session = requireExtensionSession(extension);
    const parsed = await callbackJson(session, "tools", "listTools", {});
    if (Array.isArray(parsed)) return parsed;
    if (plainObject(parsed) && Array.isArray(parsed.tools)) return parsed.tools;
    return [];
  };
  extension.getTools = extension.getAllTools;

  extension.setActiveTools = (activeOrOptions, inactive, options = {}) => {
    let payload = {};
    if (Array.isArray(activeOrOptions)) {
      payload.active = activeOrOptions.map(String);
    } else if (typeof activeOrOptions === "string") {
      payload.active = [activeOrOptions];
    } else if (plainObject(activeOrOptions)) {
      payload = { ...activeOrOptions };
      if (Array.isArray(payload.active)) payload.active = payload.active.map(String);
      if (Array.isArray(payload.inactive)) payload.inactive = payload.inactive.map(String);
    }
    if (Array.isArray(inactive)) payload.inactive = inactive.map(String);
    else if (plainObject(inactive)) Object.assign(payload, waitPayloadFrom(inactive));
    Object.assign(payload, waitPayloadFrom(options));
    return extensionActionInvoke(extension, "tools.setActive", payload);
  };

  extension.setModel = async (model, options = {}) => {
    let payload = {};
    if (typeof model === "string") {
      payload.model = model;
    } else if (plainObject(model)) {
      const provider = model.provider ?? model.providerId ?? model.provider_id;
      if (typeof provider === "string" && provider.length > 0) payload.provider = provider;
      const id = model.model ?? model.id ?? model.name;
      if (typeof id === "string" && id.length > 0) payload.model = id;
    } else if (model !== undefined && model !== null) {
      payload.model = String(model);
    }
    Object.assign(payload, waitPayloadFrom(options));
    const response = await extensionActionInvoke(extension, "model.set", payload);
    return actionSucceeded(response);
  };

  extension.getThinkingLevel = async () => {
    const session = requireExtensionSession(extension);
    try {
      const parsed = await callbackJson(session, "model", "getThinkingLevel", {});
      const level = typeof parsed === "string" ? parsed : parsed?.thinking ?? parsed?.level ?? "";
      if (typeof level === "string" && level.length > 0) session.context.thinkingLevel = level;
      return typeof level === "string" ? level : "";
    } catch {
      return session.context.thinkingLevel ?? "";
    }
  };

  extension.setThinkingLevel = async (level, options = {}) => {
    const response = await extensionActionInvoke(extension, "thinking.set", {
      level: String(level ?? ""),
      ...waitPayloadFrom(options),
    });
    return actionSucceeded(response);
  };

  extension.getSettings = async () => {
    const session = requireExtensionSession(extension);
    const response = await session.callback("action", "settings.get", {});
    if (!response.ok) throw new Error(response.error || "settings.get failed");
    const parsed = parseJsonOr(response.payload, {});
    return plainObject(parsed) ?? {};
  };

  extension.reload = (options = {}) => {
    const payload = plainObject(options) ? { ...options } : {};
    return extensionActionInvoke(extension, "session.reload", payload);
  };

  extension.resolveCapabilities = () => {
    const caps = normalizeCapabilities(extension.capabilities);
    const add = (capability) => {
      if (isToken(capability) && !caps.includes(capability)) caps.push(capability);
    };
    if (extension.eventHandlers.size > 0) {
      add("events");
      add("runtime");
    }
    if (extension.flags.size > 0 || extension.pendingNamespaces.size > 0) add("registry");
    if (extension.markdownTransformers.size > 0 || extension.toolRenderers.length > 0) add("ui");
    if (extension.explicitCapabilities) {
      extension.capabilities = caps;
      return extension.capabilities;
    }
    if (extension.tools.size > 0) add("tools");
    if (extension.commands.size > 0) add("commands");
    if (extension.hooks.size > 0) add("hooks");
    if (extension.providers.size > 0 || extension.virtualModels.size > 0) add("providers");
    if (extension.mcpServers.length > 0) add("mcp");
    if (extension.renderers.length > 0) add("ui");
    if (extension.tickHandlers.length > 0) add("runtime");
    extension.capabilities = caps;
    return extension.capabilities;
  };

  return extension;
}

function applyDeclarativeSpec(extension, spec) {
  if (Array.isArray(spec.capabilities)) {
    extension.explicitCapabilities = true;
    extension.capabilities = normalizeCapabilities(spec.capabilities);
  }
  if (typeof spec.extensionId === "string") extension.extensionId = spec.extensionId;
  else if (typeof spec.id === "string") extension.extensionId = spec.id;

  const events = spec.events ?? (spec.on && typeof spec.on === "object" && !Array.isArray(spec.on) ? spec.on : null);
  if (events && typeof events === "object") {
    for (const [event, handler] of Object.entries(events)) extension.on(event, handler);
  }
  if (spec.hooks && typeof spec.hooks === "object") {
    for (const [event, handler] of Object.entries(spec.hooks)) extension.on(event, handler);
  }
  if (Array.isArray(spec.tools)) {
    for (const tool of spec.tools) extension.registerTool(tool);
  } else if (spec.tools && typeof spec.tools === "object") {
    for (const [name, tool] of Object.entries(spec.tools)) {
      extension.registerTool(
        typeof tool === "function" ? { name, execute: tool } : { name, ...(tool ?? {}) },
      );
    }
  }
  if (Array.isArray(spec.commands)) {
    for (const command of spec.commands) extension.registerCommand(command);
  } else if (spec.commands && typeof spec.commands === "object") {
    for (const [name, command] of Object.entries(spec.commands)) {
      extension.registerCommand(
        typeof command === "function" ? { name, handler: command } : { name, ...(command ?? {}) },
      );
    }
  }
  if (Array.isArray(spec.flags)) {
    for (const flag of spec.flags) {
      if (flag && typeof flag === "object" && typeof flag.name === "string") {
        extension.registerFlag(flag.name, flag);
      }
    }
  } else if (spec.flags && typeof spec.flags === "object") {
    for (const [name, flag] of Object.entries(spec.flags)) {
      extension.registerFlag(name, flag ?? {});
    }
  }
  if (Array.isArray(spec.pendingNamespaces)) {
    for (const entry of spec.pendingNamespaces) {
      if (typeof entry === "string") {
        extension.registerPendingNamespace(entry, []);
      } else if (entry && typeof entry === "object") {
        extension.registerPendingNamespace(entry, entry.ready, entry);
      }
    }
  } else if (spec.pendingNamespaces && typeof spec.pendingNamespaces === "object") {
    for (const [name, value] of Object.entries(spec.pendingNamespaces)) {
      if (typeof value === "function") {
        extension.registerPendingNamespace(name, value);
      } else if (value && typeof value === "object" && typeof value.then === "function") {
        extension.registerPendingNamespace(name, value);
      } else if (Array.isArray(value)) {
        extension.registerPendingNamespace(name, value);
      } else if (value && typeof value === "object") {
        extension.registerPendingNamespace({ name, ...value }, value.ready, value);
      } else {
        extension.registerPendingNamespace(name, value);
      }
    }
  }
  if (Array.isArray(spec.providers)) {
    for (const provider of spec.providers) extension.registerProvider(provider);
  } else if (spec.providers && typeof spec.providers === "object") {
    for (const [id, provider] of Object.entries(spec.providers)) {
      extension.registerProvider(id, provider ?? {});
    }
  }
  if (Array.isArray(spec.virtualModels)) {
    for (const model of spec.virtualModels) extension.registerVirtualModel(model);
  } else if (spec.virtualModels && typeof spec.virtualModels === "object") {
    for (const [id, model] of Object.entries(spec.virtualModels)) {
      extension.registerVirtualModel({ id, ...(plainObject(model) ?? {}) });
    }
  }
  const servers = spec.mcpServers ?? spec.mcp_servers ?? spec.mcp;
  if (Array.isArray(servers)) {
    for (const server of servers) extension.registerMcpServer(server);
  } else if (servers && typeof servers === "object") {
    for (const [name, server] of Object.entries(servers)) {
      extension.registerMcpServer({ name, ...(server ?? {}) });
    }
  }
  if (Array.isArray(spec.renderers)) {
    for (const renderer of spec.renderers) extension.registerRenderer(renderer);
  } else if (spec.renderers && typeof spec.renderers === "object") {
    for (const [name, renderer] of Object.entries(spec.renderers)) {
      extension.registerRenderer({ name, ...(renderer ?? {}) });
    }
  }
  if (Array.isArray(spec.shortcuts)) {
    for (const shortcut of spec.shortcuts) extension.registerShortcut(shortcut);
  }
  if (spec.handlers && typeof spec.handlers === "object") {
    for (const [route, handler] of Object.entries(spec.handlers)) extension.handle(route, handler);
  }
  if (typeof spec.tick === "function") extension.onTick(spec.tick);
  if (typeof spec.onTick === "function" && spec.onTick !== extension.onTick) extension.onTick(spec.onTick);
  if (typeof spec.setup === "function") spec.setup(extension);
  if (typeof spec.activate === "function") spec.activate(extension);
}

/**
 * Define an extension. Accepts either an imperative setup function receiving the
 * extension API object or a declarative spec object (capabilities, hooks/events,
 * tools, commands, providers, mcpServers, renderers, shortcuts, handlers, tick).
 * The returned object also exposes on/registerTool/registerCommand/... methods
 * so it can be built imperatively before serveExtension is called.
 */
export function defineExtension(spec = {}) {
  const extension = createExtensionState();
  if (typeof spec === "function") {
    spec(extension);
  } else if (spec && typeof spec === "object") {
    applyDeclarativeSpec(extension, spec);
  }
  extension.resolveCapabilities();
  return extension;
}

export function createContext(extension, session) {
  const abortSignal = createAbortSignal();
  const ctx = {
    cwd: process.cwd(),
    workspace: process.cwd(),
    extensionId: extension.extensionId ?? "",
    permissionMode: "",
    projectTrusted: false,
    mode: "",
    hasUI: false,
    provider: "",
    model: "",
    thinkingLevel: "",
    scopedModels: [],
    signal: abortSignal.signal,
    _abortSignal: abortSignal,
    _isIdle: true,
    _hasPendingMessages: false,
    async getContext() {
      const response = await session.callback("context", "getContext", {});
      if (!response.ok) throw new Error(response.error || "context callback failed");
      const parsed = parseJsonOr(response.payload, {}) ?? {};
      if (typeof parsed.cwd === "string" && parsed.cwd.length > 0) ctx.cwd = parsed.cwd;
      if (typeof parsed.workspace === "string" && parsed.workspace.length > 0) ctx.workspace = parsed.workspace;
      const extensionId = parsed.extension ?? parsed.extensionId;
      if (typeof extensionId === "string" && extensionId.length > 0) {
        ctx.extensionId = extensionId;
        extension.extensionId = extensionId;
      }
      if (typeof parsed.permission_mode === "string") ctx.permissionMode = parsed.permission_mode;
      if (typeof parsed.mode === "string") ctx.mode = parsed.mode;
      if (typeof parsed.project_trusted === "boolean") ctx.projectTrusted = parsed.project_trusted;
      if (typeof parsed.projectTrusted === "boolean") ctx.projectTrusted = parsed.projectTrusted;
      if (typeof parsed.hasUI === "boolean") ctx.hasUI = parsed.hasUI;
      else if (typeof parsed.has_ui === "boolean") ctx.hasUI = parsed.has_ui;
      if (typeof parsed.provider === "string") ctx.provider = parsed.provider;
      if (typeof parsed.model === "string") ctx.model = parsed.model;
      if (typeof parsed.thinking === "string") ctx.thinkingLevel = parsed.thinking;
      if (Array.isArray(parsed.scopedModels)) ctx.scopedModels = parsed.scopedModels;
      else if (typeof parsed.scopedModelsJson === "string") {
        const scoped = parseJsonOr(parsed.scopedModelsJson, null);
        if (Array.isArray(scoped)) ctx.scopedModels = scoped;
      }
      if (typeof parsed.isIdle === "boolean") ctx._isIdle = parsed.isIdle;
      if (typeof parsed.hasPendingMessages === "boolean") ctx._hasPendingMessages = parsed.hasPendingMessages;
      return parsed;
    },
    async isProjectTrusted() {
      try {
        const response = await session.callback("context", "isProjectTrusted", {});
        if (!response.ok) throw new Error(response.error || "isProjectTrusted callback failed");
        const parsed = parseJsonOr(response.payload, undefined);
        const trusted = typeof parsed === "boolean"
          ? parsed
          : Boolean(plainObject(parsed) ? parsed.projectTrusted ?? parsed.project_trusted : parsed);
        ctx.projectTrusted = trusted;
        return trusted;
      } catch {
        return ctx.projectTrusted;
      }
    },
    ui: {
      async select(title, choices = [], options = {}) {
        let values;
        let opts = options;
        if (plainObject(choices) && !Array.isArray(choices)) {
          opts = { ...choices, ...(plainObject(options) ?? {}) };
          const raw = choices.options ?? choices.choices ?? [];
          values = Array.isArray(raw) ? raw.map((value) => String(value)) : [];
        } else {
          values = Array.isArray(choices) ? choices.map((value) => String(value)) : [];
        }
        const payload = { title: String(title ?? ""), options: values, ...dialogOptionsPayload(opts) };
        return abortableUiCallback(session, "select", payload, opts, () => ({ cancelled: true, value: "" }));
      },
      async confirm(title, message = "", options = {}) {
        let text = message;
        let opts = options;
        if (plainObject(message)) {
          opts = { ...message, ...(plainObject(options) ?? {}) };
          text = "";
        }
        const payload = { title: String(title ?? ""), message: String(text ?? ""), ...dialogOptionsPayload(opts) };
        return abortableUiCallback(session, "confirm", payload, opts, () => ({ cancelled: true, confirmed: false }));
      },
      async input(title, placeholder = "", options = {}) {
        let text = placeholder;
        let opts = options;
        if (plainObject(placeholder)) {
          opts = { ...placeholder, ...(plainObject(options) ?? {}) };
          text = "";
        }
        const payload = { title: String(title ?? ""), placeholder: String(text ?? ""), ...dialogOptionsPayload(opts) };
        return abortableUiCallback(session, "input", payload, opts, () => ({ cancelled: true, value: "" }));
      },
      async editor(title, prefill = "", options = {}) {
        let text = prefill;
        let opts = options;
        if (plainObject(prefill)) {
          opts = { ...prefill, ...(plainObject(options) ?? {}) };
          text = "";
        }
        const payload = { title: String(title ?? ""), prefill: String(text ?? ""), ...dialogOptionsPayload(opts) };
        return abortableUiCallback(session, "editor", payload, opts, () => ({ cancelled: true, value: "" }));
      },
      async getEditorText() {
        const parsed = await uiCallbackResult(await session.callback("ui", "getEditorText", {}));
        if (typeof parsed === "string") return parsed;
        return plainObject(parsed) && typeof parsed.text === "string" ? parsed.text : "";
      },
      async getToolsExpanded() {
        const parsed = await uiCallbackResult(await session.callback("ui", "getToolsExpanded", {}));
        if (typeof parsed === "boolean") return parsed;
        return Boolean(plainObject(parsed) ? parsed.expanded : parsed);
      },
      async setToolsExpanded(expanded) {
        return uiCallbackResult(await session.callback("ui", "setToolsExpanded", { expanded: Boolean(expanded) }));
      },
      async setWorkingMessage(text) {
        return uiCallbackResult(await session.callback("ui", "setWorkingMessage", { text: String(text ?? "") }));
      },
      async setWorkingVisible(visible) {
        return uiCallbackResult(await session.callback("ui", "setWorkingVisible", { visible: Boolean(visible) }));
      },
      async setWorkingIndicator(frames, intervalMs) {
        let list = frames;
        let interval = intervalMs;
        if (plainObject(frames)) {
          list = frames.frames;
          interval = frames.interval_ms ?? frames.intervalMs ?? intervalMs;
        }
        const payload = { frames: Array.isArray(list) ? list.map((value) => String(value)) : [] };
        if (typeof interval === "number" && Number.isFinite(interval) && interval >= 0) {
          payload.interval_ms = Math.floor(interval);
        }
        return uiCallbackResult(await session.callback("ui", "setWorkingIndicator", payload));
      },
      async setHiddenThinkingLabel(text) {
        return uiCallbackResult(await session.callback("ui", "setHiddenThinkingLabel", { text: String(text ?? "") }));
      },
      async getAllThemes() {
        const parsed = await uiCallbackResult(await session.callback("ui", "getAllThemes", {}));
        const list = Array.isArray(parsed)
          ? parsed
          : plainObject(parsed) && Array.isArray(parsed.themes)
            ? parsed.themes
            : [];
        return list.map((item) => createThemeObject(item));
      },
      async getTheme(name) {
        const payload = { name: typeof name === "string" ? name : "" };
        const parsed = await uiCallbackResult(await session.callback("ui", "getTheme", payload));
        const source = plainObject(parsed) && parsed.theme !== undefined ? parsed.theme : parsed;
        return createThemeObject(source);
      },
      async setTheme(name) {
        return uiCallbackResult(await session.callback("ui", "setTheme", { name: String(name ?? "") }));
      },
      async getEditorComponent() {
        const parsed = await uiCallbackResult(await session.callback("ui", "getEditorComponent", {}));
        if (parsed === null || parsed === undefined) return null;
        if (typeof parsed === "string") return parsed;
        if (plainObject(parsed) && Object.prototype.hasOwnProperty.call(parsed, "document")) return parsed.document ?? null;
        if (isUiDocumentObject(parsed)) return parsed;
        return null;
      },
      async setEditorComponent(component) {
        const payload = {};
        if (component !== undefined && component !== null) {
          let doc = component;
          if (typeof doc === "function") doc = await doc(ctx);
          payload.document = await normalizeComponentDocument(doc, ctx);
        }
        return uiCallbackResult(await session.callback("ui", "setEditorComponent", payload));
      },
      async addAutocompleteProvider(provider, options = {}) {
        if (!provider || (typeof provider !== "object" && typeof provider !== "function")) {
          throw new TypeError("invalid autocomplete provider");
        }
        const opts = plainObject(options) ?? {};
        const id = typeof provider.id === "string" && provider.id.length > 0
          ? provider.id
          : typeof opts.id === "string" && opts.id.length > 0
            ? opts.id
            : `autocomplete-${extension.autocompleteProviders.length + 1}`;
        extension.autocompleteProviders.push({ id, provider });
        const response = await session.callback("ui", "addAutocompleteProvider", { id });
        return uiCallbackResult(response);
      },
      async custom(factoryOrOptions, options = {}) {
        const opts = plainObject(options) ?? {};
        let source = factoryOrOptions;
        let wrapper = {};
        if (plainObject(factoryOrOptions)) {
          const object = factoryOrOptions;
          const looksLikeOptions = !isUiDocumentObject(object)
            && ("document" in object || typeof object.factory === "function" || "overlay" in object
              || "overlay_options" in object || "overlayOptions" in object || "timeout_ms" in object || "timeout" in object);
          if (looksLikeOptions) {
            wrapper = { ...object };
            source = object.document ?? object.factory;
          }
        }
        const merged = { ...opts, ...wrapper };
        if (merged.interactive === true) {
          if (merged.signal && merged.signal.aborted) return { action: "cancel", cancelled: true };
          return runInteractiveCustomUi({ session, ctx, extension, source, wrapper, merged });
        }
        if (typeof source === "function") source = await source(ctx, merged);
        if (source && typeof source.then === "function") source = await source;
        if (plainObject(source) && !isUiDocumentObject(source)
            && ("document" in source || "overlay" in source || "overlay_options" in source || "overlayOptions" in source)) {
          wrapper = { ...wrapper, ...source };
          source = source.document;
        }
        const document = source === undefined || source === null
          ? { version: 1, kind: "component", id: "comp1", title: "", text: "", children: [] }
          : await normalizeCustomUiDocument(source, extension, ctx);
        const payload = { document };
        const overlay = merged.overlay ?? wrapper.overlay;
        if (overlay !== undefined) payload.overlay = overlay;
        const overlayOptions = merged.overlay_options ?? merged.overlayOptions ?? wrapper.overlay_options ?? wrapper.overlayOptions;
        if (overlayOptions !== undefined) payload.overlay_options = overlayOptions;
        const timeout = merged.timeout_ms ?? merged.timeout ?? wrapper.timeout_ms ?? wrapper.timeout;
        if (typeof timeout === "number" && Number.isFinite(timeout) && timeout >= 0) payload.timeout_ms = Math.floor(timeout);
        return abortableUiCallback(session, "custom", payload, merged, () => ({ action: "cancel", cancelled: true }));
      },
      async updateRenderer(target, name, docOrFn) {
        let source = docOrFn;
        if (typeof source === "function") source = await source(ctx);
        if (source && typeof source.then === "function") source = await source;
        if (plainObject(source) && source.document !== undefined && !isUiDocumentObject(source)) source = source.document;
        const document = await normalizeCustomUiDocument(source, extension, ctx);
        return uiCallbackResult(await session.callback("ui", "renderer_update", {
          target: String(target ?? ""),
          name: String(name ?? ""),
          extension: extension.extensionId ?? "",
          document,
        }));
      },
      onTerminalInput(handler) {
        if (typeof handler !== "function") throw new TypeError("terminal input handler must be a function");
        extension.terminalInputHandlers.push(handler);
        let active = true;
        const unsubscribe = () => {
          if (!active) return;
          active = false;
          const list = extension.terminalInputHandlers;
          const index = list.indexOf(handler);
          if (index >= 0) list.splice(index, 1);
        };
        Object.setPrototypeOf(unsubscribe, ctx.ui);
        return unsubscribe;
      },
      notify(message, type = "info") {
        const notifyType = typeof type === "string" && type.length > 0 ? type : "info";
        return session.notify("ui.notify", { notifyType, message: String(message ?? "") });
      },
      setStatus(key, text) {
        return session.notify("ui.setStatus", { statusKey: String(key ?? ""), statusText: String(text ?? "") });
      },
      setWidget(key, lines) {
        if (isUiDocumentObject(lines) || (Array.isArray(lines) && lines.length === 1 && isUiDocumentObject(lines[0]))) {
          const source = Array.isArray(lines) ? lines[0] : lines;
          return session.notify("ui.setWidget", {
            widgetKey: String(key ?? ""),
            document: uiDocumentForNotification(source, "widget", key),
          });
        }
        const values = Array.isArray(lines) ? lines.map((line) => String(line)) : [String(lines ?? "")];
        return session.notify("ui.setWidget", { widgetKey: String(key ?? ""), widgetLines: values });
      },
      setHeader(lines) {
        if (isUiDocumentObject(lines) || (Array.isArray(lines) && lines.length === 1 && isUiDocumentObject(lines[0]))) {
          const source = Array.isArray(lines) ? lines[0] : lines;
          return session.notify("ui.setHeader", {
            document: uiDocumentForNotification(source, "header", null),
          });
        }
        const values = Array.isArray(lines) ? lines.map((line) => String(line)) : [String(lines ?? "")];
        return session.notify("ui.setHeader", { lines: values });
      },
      setFooter(lines) {
        if (isUiDocumentObject(lines) || (Array.isArray(lines) && lines.length === 1 && isUiDocumentObject(lines[0]))) {
          const source = Array.isArray(lines) ? lines[0] : lines;
          return session.notify("ui.setFooter", {
            document: uiDocumentForNotification(source, "footer", null),
          });
        }
        const values = Array.isArray(lines) ? lines.map((line) => String(line)) : [String(lines ?? "")];
        return session.notify("ui.setFooter", { lines: values });
      },
      document(documentOrFn) {
        return session.notify("ui.document", uiDocumentForNotification(documentOrFn, "component", null));
      },
      setTitle(title) {
        return session.notify("ui.setTitle", { title: String(title ?? "") });
      },
      setEditorText(text) {
        return session.notify("ui.set_editor_text", { text: String(text ?? "") });
      },
      pasteToEditor(text) {
        return session.notify("ui.pasteToEditor", { text: String(text ?? "") });
      },
      component(documentOrFn) {
        return normalizeComponentDocument(documentOrFn, ctx);
      },
      canvas(rows, options = {}) {
        return canvasNode(rows, options);
      },
    },
    events: {
      on: extension.events.on,
      emit: (topic, data) => emitExtensionEvent(extension, topic, data, session),
    },
    getFlag: (name) => getExtensionFlag(extension, session, name),
    getAllFlags: () => getAllExtensionFlags(extension, session),
    async registerFlag(name, definition) {
      const { flag, payload } = addFlagLocal(extension, name, definition);
      const promise = registryRegister("flag", flag.name, payload);
      markHostRegistrationSent(extension, "flag", flag.name, promise);
      return promise;
    },
    registerMessageRenderer(customType, renderer) {
      const built = registerTypedRendererLocal(extension, "message", customType, renderer);
      const promise = registryRegister("renderer", customType, built.hostDefinition);
      markHostRegistrationSent(extension, "renderer", customType, promise);
      return promise;
    },
    registerEntryRenderer(customType, renderer) {
      const built = registerTypedRendererLocal(extension, "entry", customType, renderer);
      const promise = registryRegister("renderer", customType, built.hostDefinition);
      markHostRegistrationSent(extension, "renderer", customType, promise);
      return promise;
    },
    registerComponent(name, renderer) {
      const built = registerTypedRendererLocal(extension, "component", name, renderer);
      const promise = registryRegister("renderer", name, built.hostDefinition);
      markHostRegistrationSent(extension, "renderer", name, promise);
      return promise;
    },
    registerMarkdownTransformer(transformer, options = {}) {
      const registered = registerMarkdownTransformerLocal(extension, transformer, options);
      const promise = registryRegister("renderer", registered.name, registered.hostDefinition);
      markHostRegistrationSent(extension, "renderer", registered.name, promise);
      return promise;
    },
    registerPendingNamespace(namespace, ready, options) {
      return registerPendingNamespaceLocal(extension, namespace, ready, options, session);
    },
    getPendingNamespaces() {
      return getPendingNamespacesSnapshot(extension);
    },
    sessionManager: {
      async getCwd() {
        const parsed = await sessionCallback("getCwd", {});
        return typeof parsed === "string" ? parsed : plainObject(parsed) ? parsed.cwd ?? "" : "";
      },
      async getSessionDir() {
        const parsed = await sessionCallback("getSessionDir", {});
        return typeof parsed === "string" ? parsed : plainObject(parsed) ? parsed.sessionDir ?? parsed.session_dir ?? parsed.dir ?? "" : "";
      },
      async getSessionId() {
        const parsed = await sessionCallback("getSessionId", {});
        return typeof parsed === "string" ? parsed : plainObject(parsed) ? parsed.sessionId ?? parsed.session_id ?? parsed.id ?? "" : "";
      },
      async getSessionFile() {
        const parsed = await sessionCallback("getSessionFile", {});
        return typeof parsed === "string" ? parsed : plainObject(parsed) ? parsed.sessionFile ?? parsed.session_file ?? "" : "";
      },
      async getSessionName() {
        const parsed = await sessionCallback("getSessionName", {});
        return typeof parsed === "string" ? parsed : plainObject(parsed) ? parsed.sessionName ?? parsed.session_name ?? parsed.name ?? "" : "";
      },
      async getHeader() {
        return await sessionCallback("getHeader", {});
      },
      async getEntries() {
        const parsed = await sessionCallback("getEntries", {});
        if (Array.isArray(parsed)) return parsed;
        return plainObject(parsed) && Array.isArray(parsed.entries) ? parsed.entries : [];
      },
      async getEntry(id) {
        const parsed = await sessionCallback("getEntry", { id: String(id ?? "") });
        return parsed === undefined ? null : parsed;
      },
      async getBranch(leaf) {
        const payload = leaf === undefined || leaf === null ? {} : { leaf: String(leaf) };
        const parsed = await sessionCallback("getBranch", payload);
        if (Array.isArray(parsed)) return parsed;
        return plainObject(parsed) && Array.isArray(parsed.entries) ? parsed.entries : [];
      },
      async getTree() {
        return await sessionCallback("getTree", {});
      },
      async getLeafId() {
        const parsed = await sessionCallback("getLeafId", {});
        if (typeof parsed === "string") return parsed;
        return plainObject(parsed) ? parsed.leafId ?? parsed.leaf ?? "" : "";
      },
      async getLeafEntry() {
        const parsed = await sessionCallback("getLeafEntry", {});
        return parsed === undefined ? null : parsed;
      },
      async getLabel(target) {
        const payload = target === undefined || target === null ? {} : { target: String(target) };
        const parsed = await sessionCallback("getLabel", payload);
        if (Array.isArray(parsed)) return parsed;
        return plainObject(parsed) && Array.isArray(parsed.labels) ? parsed.labels : [];
      },
      async buildContextEntries() {
        const parsed = await sessionCallback("buildContextEntries", {});
        if (Array.isArray(parsed)) return parsed;
        return plainObject(parsed) && Array.isArray(parsed.entries) ? parsed.entries : [];
      },
      async buildSessionProjection() {
        return await sessionCallback("buildSessionProjection", {});
      },
      async getSessionState() {
        return await sessionCallback("state", {});
      },
    },
    modelRegistry: {
      async getModel() {
        try {
          const parsed = await modelCallback("getModel", {});
          updateModelContext(parsed);
          return parsed;
        } catch (error) {
          return { ok: false, error: errorMessage(error), provider: ctx.provider, model: ctx.model, thinking: ctx.thinkingLevel, mode: ctx.mode };
        }
      },
      async getProvider() {
        try {
          return await modelCallback("getProvider", {});
        } catch (error) {
          return { ok: false, error: errorMessage(error), provider: ctx.provider, model: ctx.model, configured: Boolean(ctx.provider) };
        }
      },
      async getThinkingLevel() {
        try {
          const parsed = await modelCallback("getThinkingLevel", {});
          const level = typeof parsed === "string" ? parsed : plainObject(parsed) ? parsed.thinking ?? parsed.level ?? "" : "";
          if (typeof level === "string" && level.length > 0) ctx.thinkingLevel = level;
          return typeof level === "string" ? level : "";
        } catch {
          return ctx.thinkingLevel;
        }
      },
      async getScopedModels() {
        try {
          const parsed = await modelCallback("getScopedModels", {});
          const list = Array.isArray(parsed)
            ? parsed
            : plainObject(parsed) && Array.isArray(parsed.models)
              ? parsed.models
              : plainObject(parsed) && Array.isArray(parsed.scopedModels)
                ? parsed.scopedModels
                : [];
          ctx.scopedModels = list;
          return list;
        } catch {
          return ctx.scopedModels;
        }
      },
      async getProviderAuth(provider) {
        const payload = typeof provider === "string" && provider.length > 0 ? { provider } : {};
        try {
          return await modelCallback("getProviderAuth", payload);
        } catch (error) {
          return {
            provider: typeof provider === "string" ? provider : ctx.provider,
            methods: [],
            configured: false,
            error: errorMessage(error),
          };
        }
      },
      streamSimple: (...args) => modelRequestCall("stream", ...args),
      complete: (...args) => modelRequestCall("complete", ...args),
      stream: (...args) => modelRequestCall("stream", ...args),
    },
    async isIdle() {
      try {
        const parsed = await sessionCallback("isIdle", {});
        const idle = typeof parsed === "boolean" ? parsed : Boolean(plainObject(parsed) ? parsed.isIdle ?? parsed.idle : parsed);
        ctx._isIdle = idle;
        return idle;
      } catch {
        return ctx._isIdle;
      }
    },
    async abort(options = {}) {
      return extensionActionInvoke(extension, "session.abort", plainObject(options) ?? {});
    },
    async hasPendingMessages() {
      try {
        const parsed = await sessionCallback("hasPendingMessages", {});
        const pending = typeof parsed === "boolean"
          ? parsed
          : Boolean(plainObject(parsed) ? parsed.hasPendingMessages ?? parsed.pending : parsed);
        ctx._hasPendingMessages = pending;
        return pending;
      } catch {
        return ctx._hasPendingMessages;
      }
    },
    async shutdown(options = {}) {
      let payload = {};
      if (typeof options === "string") payload.reason = options;
      else if (plainObject(options)) {
        if (typeof options.reason === "string") payload.reason = options.reason;
        Object.assign(payload, waitPayloadFrom(options));
      }
      return extensionActionInvoke(extension, "session.shutdown", payload);
    },
    async getContextUsage() {
      try {
        const parsed = await sessionCallback("getContextUsage", {});
        return plainObject(parsed) ?? {};
      } catch {
        return {};
      }
    },
    async compact(options = {}) {
      let payload = {};
      if (typeof options === "string") payload.instructions = options;
      else if (plainObject(options)) payload = { ...options };
      return extensionActionInvoke(extension, "session.compact", payload);
    },
    async getSystemPrompt() {
      try {
        const parsed = await sessionCallback("getSystemPrompt", {});
        if (typeof parsed === "string") return parsed;
        return plainObject(parsed) && typeof parsed.systemPrompt === "string" ? parsed.systemPrompt : "";
      } catch {
        return "";
      }
    },
    async getSystemPromptOptions() {
      try {
        const parsed = await sessionCallback("getSystemPromptOptions", {});
        return plainObject(parsed) ?? {};
      } catch {
        return {};
      }
    },
    async waitForIdle(options = {}) {
      let timeout;
      if (typeof options === "number") timeout = options;
      else if (plainObject(options)) timeout = options.timeout_ms ?? options.timeout;
      const payload = {};
      if (typeof timeout === "number" && Number.isFinite(timeout) && timeout >= 0) {
        payload.timeout_ms = Math.min(Math.floor(timeout), MAX_ACTION_WAIT_MS);
      }
      try {
        const parsed = await sessionCallback("waitForIdle", payload, payload.timeout_ms ? callbackTimeoutOption({ timeout_ms: payload.timeout_ms }) : undefined);
        if (plainObject(parsed) && typeof parsed.isIdle === "boolean") ctx._isIdle = parsed.isIdle;
        return plainObject(parsed) ?? { isIdle: ctx._isIdle, waitedMs: 0 };
      } catch {
        return { isIdle: ctx._isIdle, waitedMs: 0 };
      }
    },
    async newSession(options = {}) {
      const payload = typeof options === "string"
        ? { name: options }
        : plainObject(options)
          ? { ...options }
          : {};
      return extensionActionInvoke(extension, "session.new", payload);
    },
    async fork(entryId, options = {}) {
      const opts = plainObject(options) ?? {};
      const payload = plainObject(entryId) && Object.keys(opts).length === 0
        ? { ...entryId }
        : { entry: String(entryId ?? ""), ...opts };
      return extensionActionInvoke(extension, "session.fork", payload);
    },
    async navigateTree(targetId, options = {}) {
      const opts = plainObject(options) ?? {};
      const payload = plainObject(targetId) && Object.keys(opts).length === 0
        ? { ...targetId }
        : { target: String(targetId ?? ""), ...opts };
      return extensionActionInvoke(extension, "session.navigateTree", payload);
    },
    async switchSession(sessionPath, options = {}) {
      const opts = plainObject(options) ?? {};
      const payload = plainObject(sessionPath) && Object.keys(opts).length === 0
        ? { ...sessionPath }
        : { path: String(sessionPath ?? ""), ...opts };
      return extensionActionInvoke(extension, "session.switch", payload);
    },
    async reload(options = {}) {
      const payload = plainObject(options) ? { ...options } : {};
      return extensionActionInvoke(extension, "session.reload", payload);
    },
    async executeTool(name, args = {}, options = {}) {
      const toolName = typeof name === "string" && name.length > 0 ? name : "";
      if (toolName.length === 0) {
        return { content: [{ type: "text", text: "invalid tool name" }], isError: true };
      }
      const opts = plainObject(options) ?? {};
      if (opts.signal && opts.signal.aborted) {
        return { content: [{ type: "text", text: "aborted" }], isError: true };
      }
      const payload = { tool: toolName, arguments: plainObject(args) ?? {} };
      const parent = opts.parent_call_id ?? opts.parentCallId;
      if (typeof parent === "string" && parent.length > 0) payload.parent_call_id = parent;
      const timeout = opts.timeout_ms ?? opts.timeoutMs;
      if (typeof timeout === "number" && Number.isFinite(timeout) && timeout > 0) {
        payload.timeout_ms = Math.max(1, Math.min(60000, Math.floor(timeout)));
      }
      let listener = null;
      if (typeof opts.onUpdate === "function") {
        listener = opts.onUpdate;
        if (!session.toolUpdateListeners) session.toolUpdateListeners = new Map();
        if (!session.toolUpdateListeners.has(toolName)) session.toolUpdateListeners.set(toolName, new Set());
        session.toolUpdateListeners.get(toolName).add(listener);
      }
      try {
        const timeoutOption = payload.timeout_ms ? { timeoutMs: Math.max(30000, payload.timeout_ms + 5000) } : undefined;
        const call = session.callback("tools", "execute", payload, timeoutOption);
        const response = await raceCallbackWithSignal(call, opts.signal, { ok: false, aborted: true });
        if (response && response.aborted === true) {
          return { content: [{ type: "text", text: "aborted" }], isError: true };
        }
        if (!response.ok) {
          return { content: [{ type: "text", text: response.error || "tool execution failed" }], isError: true };
        }
        const parsed = parseJsonOr(response.payload, undefined);
        if (parsed === undefined) return normalizeToolResult(response.payload, { allowHostMeta: true });
        return normalizeToolResult(parsed, { allowHostMeta: true });
      } catch (error) {
        return { content: [{ type: "text", text: errorMessage(error) }], isError: true };
      } finally {
        if (listener) {
          const set = session.toolUpdateListeners?.get(toolName);
          if (set) {
            set.delete(listener);
            if (set.size === 0) session.toolUpdateListeners.delete(toolName);
          }
        }
      }
    },
    async getSettings() {
      return extension.getSettings();
    },
    getMcpServers: () => extension.getMcpServers(),
    sendMessage: (message, options = {}) => extension.sendMessage(message, options),
    sendUserMessage: (content, options = {}) => extension.sendUserMessage(content, options),
    appendEntry: (customType, data) => extension.appendEntry(customType, data),
    appendUsage: (record = {}) => extension.appendUsage(record),
    setSessionName: (name, options = {}) => extension.setSessionName(name, options),
    getSessionName: () => extension.getSessionName(),
    setLabel: (entryId, label, options = {}) => extension.setLabel(entryId, label, options),
    exec: (command, args = [], options = {}) => extension.exec(command, args, options),
    setModel: (model, options = {}) => extension.setModel(model, options),
    getThinkingLevel: () => extension.getThinkingLevel(),
    setThinkingLevel: (level, options = {}) => extension.setThinkingLevel(level, options),
    getActiveTools: () => extension.getActiveTools(),
    getAllTools: () => extension.getAllTools(),
    setActiveTools: (active, inactive, options = {}) => extension.setActiveTools(active, inactive, options),
    getCommands: () => extension.getCommands(),
    registerToolRenderer: (resolver) => extension.registerToolRenderer(resolver),
    registerVirtualModel: (definition, maybe) => extension.registerVirtualModel(definition, maybe),
    unregisterVirtualModel: (definition, maybe) => extension.unregisterVirtualModel(definition, maybe),
    action: createActionContext(extension, session),
    registryRegister,
    registryUnregister,
    registry: { register: registryRegister, unregister: registryUnregister },
    registerTool: (nameOrDefinition, definition) => registryRegister("tool", nameOrDefinition, definition),
    registerCommand: (nameOrDefinition, definition) => registryRegister("command", nameOrDefinition, definition),
    registerShortcut: (nameOrDefinition, definition) => registryRegister("shortcut", nameOrDefinition, definition),
    registerProvider: (nameOrDefinition, definition) => registryRegister("provider", nameOrDefinition, definition),
    registerMcpServer: (nameOrDefinition, definition) => registryRegister("mcp", nameOrDefinition, definition),
    registerRenderer: (nameOrDefinition, definition) => registryRegister("renderer", nameOrDefinition, definition),
    unregisterTool: (name) => registryUnregister("tool", name),
    unregisterCommand: (name) => registryUnregister("command", name),
    unregisterShortcut: (name) => registryUnregister("shortcut", name),
    unregisterProvider: (name) => registryUnregister("provider", name),
    unregisterMcpServer: (name) => registryUnregister("mcp", name),
    unregisterRenderer: (name) => registryUnregister("renderer", name),
  };

  async function sessionCallback(operation, payload = {}, options) {
    const response = await session.callback("session", operation, payload, options);
    if (!response.ok) throw new Error(response.error || `session/${operation} failed`);
    const parsed = parseJsonOr(response.payload, undefined);
    return parsed === undefined ? response.payload : parsed;
  }

  async function modelCallback(operation, payload = {}) {
    const response = await session.callback("model", operation, payload);
    if (!response.ok) throw new Error(response.error || `model/${operation} failed`);
    const parsed = parseJsonOr(response.payload, undefined);
    return parsed === undefined ? response.payload : parsed;
  }

  function updateModelContext(parsed) {
    if (!plainObject(parsed)) return;
    if (typeof parsed.provider === "string") ctx.provider = parsed.provider;
    if (typeof parsed.model === "string") ctx.model = parsed.model;
    if (typeof parsed.thinking === "string") ctx.thinkingLevel = parsed.thinking;
    if (typeof parsed.mode === "string") ctx.mode = parsed.mode;
  }

  async function modelRequestCall(operation, ...args) {
    const payload = modelRequestPayload(args);
    const modelId = typeof payload.model === "string"
      ? payload.model
      : plainObject(payload.model)
        ? payload.model.id ?? payload.model.name ?? ""
        : "";
    try {
      const response = await session.callback("model", operation, payload);
      if (!response.ok) {
        return {
          ok: false,
          error: response.error || `model/${operation} failed`,
          provider: ctx.provider,
          model: modelId,
        };
      }
      const parsed = parseJsonOr(response.payload, undefined);
      if (parsed === undefined) return response.payload;
      return parsed;
    } catch (error) {
      return { ok: false, error: errorMessage(error), provider: ctx.provider, model: modelId };
    }
  }

  const toolsContext = async () => ctx.getAllTools();
  toolsContext.list = () => ctx.getAllTools();
  toolsContext.getTools = () => ctx.getAllTools();
  toolsContext.getAll = () => ctx.getAllTools();
  toolsContext.getActive = () => ctx.getActiveTools();
  toolsContext.getActiveTools = () => ctx.getActiveTools();
  toolsContext.execute = (name, args, options) => ctx.executeTool(name, args, options);
  toolsContext.setActive = (active, inactive, options) => ctx.setActiveTools(active, inactive, options);
  ctx.tools = toolsContext;

  async function registryRegister(kind, nameOrDefinition, definition) {
    if (!REGISTRY_KINDS.includes(kind)) throw new Error(`unsupported registry kind: ${kind}`);
    let name;
    let sourceDefinition;
    if (typeof nameOrDefinition === "string") {
      name = nameOrDefinition;
      sourceDefinition = definition && typeof definition === "object" && !Array.isArray(definition) ? definition : {};
    } else if (nameOrDefinition && typeof nameOrDefinition === "object" && !Array.isArray(nameOrDefinition)) {
      sourceDefinition =
        definition && typeof definition === "object" && !Array.isArray(definition)
          ? definition
          : nameOrDefinition;
      name = registryIdentity(kind, nameOrDefinition) ?? registryIdentity(kind, sourceDefinition);
    } else {
      throw new Error("registry registration requires a name or definition object");
    }
    if (!isRegistryName(name)) throw new Error("invalid registry name");
    const payloadDefinition = registryDefinitionPayload(kind, name, sourceDefinition);
    const response = await session.callback("registry", "register", {
      kind,
      name,
      definition: payloadDefinition,
    });
    if (!response.ok) throw new Error(response.error || "registry register failed");
    return parseJsonOr(response.payload, { status: "registered", kind, name }) ?? { status: "registered", kind, name };
  }

  async function registryUnregister(kind, name) {
    if (!REGISTRY_KINDS.includes(kind)) throw new Error(`unsupported registry kind: ${kind}`);
    if (!isRegistryName(name)) throw new Error("invalid registry name");
    const response = await session.callback("registry", "unregister", { kind, name });
    if (!response.ok) throw new Error(response.error || "registry unregister failed");
    return parseJsonOr(response.payload, { status: "unregistered", kind, name }) ?? { status: "unregistered", kind, name };
  }

  return ctx;
}

function uiCallbackResult(response) {
  if (!response.ok) throw new Error(response.error || "extension UI callback failed");
  const parsed = parseJsonOr(response.payload, null);
  return parsed === null ? response.payload : parsed;
}

function createActionContext(extension, session) {
  async function invoke(operation, payload = {}, waitMs) {
    if (operation !== "settings.get" && !ACTION_OPERATIONS.includes(operation)) {
      throw new Error(`unsupported action operation: ${operation}`);
    }
    if (!printableString(operation, 128)) throw new Error("invalid action operation");
    const body = payload && typeof payload === "object" && !Array.isArray(payload) ? { ...payload } : {};
    if (typeof waitMs === "number" && Number.isFinite(waitMs) && waitMs >= 0) {
      body.wait_ms = Math.min(Math.floor(waitMs), MAX_ACTION_WAIT_MS);
    }
    const wait = typeof body.wait_ms === "number" && Number.isFinite(body.wait_ms)
      ? Math.max(0, Math.min(Math.floor(body.wait_ms), MAX_ACTION_WAIT_MS))
      : 0;
    const options = wait > 0 ? { timeoutMs: Math.max(30000, wait + 5000) } : undefined;
    const response = await session.callback("action", operation, body, options);
    if (!response.ok) throw new Error(response.error || `action ${operation} failed`);
    return parseJsonOr(response.payload, { status: "ok" }) ?? { status: "ok" };
  }

  const callable = (operation, payload = {}, waitMs) => invoke(operation, payload, waitMs);
  const action = Object.assign(callable, {
    invoke,
    wait: (operation, payload = {}, waitMs = MAX_ACTION_WAIT_MS) => invoke(operation, payload, waitMs),
    session: {
      compact: (payload = {}) => invoke("session.compact", payload),
      new: (payload = {}) => invoke("session.new", payload),
      switch: (payload = {}) => invoke("session.switch", payload),
      fork: (payload = {}) => invoke("session.fork", payload),
      navigateTree: (payload = {}) => invoke("session.navigateTree", payload),
      rename: (payload = {}) => invoke("session.rename", payload),
      label: (payload = {}) => invoke("session.label", payload),
      appendEntry: (payload = {}) => invoke("session.appendEntry", payload),
      appendUsage: (payload = {}) => invoke("session.appendUsage", payload),
      abort: (payload = {}) => invoke("session.abort", payload),
      reload: (payload = {}) => invoke("session.reload", payload),
      message: (payload = {}) => invoke("session.message", payload),
      setName: (payload = {}) => invoke("session.setName", payload),
      setModel: (payload = {}) => invoke("session.setModel", payload),
      setThinking: (payload = {}) => invoke("session.setThinking", payload),
      shutdown: (payload = {}) => invoke("session.shutdown", payload),
      waitForIdle: (payload = {}) => invoke("session.waitForIdle", payload),
      getContextUsage: (payload = {}) => invoke("session.getContextUsage", payload),
      getSystemPrompt: (payload = {}) => invoke("session.getSystemPrompt", payload),
      getSystemPromptOptions: (payload = {}) => invoke("session.getSystemPromptOptions", payload),
      getMcpServers: (payload = {}) => invoke("session.getMcpServers", payload),
      getCommands: (payload = {}) => invoke("session.getCommands", payload),
      getSettings: (payload = {}) => invoke("session.getSettings", payload),
    },
    model: { set: (payload = {}) => invoke("model.set", payload) },
    thinking: { set: (payload = {}) => invoke("thinking.set", payload) },
    tools: {
      setActive: (payload = {}) => invoke("tools.setActive", payload),
      execute: (payload = {}) => invoke("tools.execute", payload),
      getActive: (payload = {}) => invoke("tools.getActive", payload),
      getAll: (payload = {}) => invoke("tools.getAll", payload),
    },
    process: { exec: (payload = {}) => invoke("process.exec", payload) },
    settings: { get: () => invoke("settings.get", {}) },
  });
  action.getSettings = () => action.settings.get();
  return action;
}

export class ExtensionSession {
  constructor(extension, options = {}) {
    this.extension = extension;
    this.extension.resolveCapabilities();
    this.input = options.input ?? process.stdin;
    this.output = options.output ?? process.stdout;
    this.callbackTimeoutMs = options.callbackTimeoutMs ?? 30000;
    this.decoder = new FrameDecoder({ maxPayload: options.maxFramePayload ?? MAX_MESSAGE_FRAME_BYTES });
    this.pendingCallbacks = new Map();
    this.toolUpdateListeners = new Map();
    this.nextCallbackId = 1;
    this.nextNotificationId = 1;
    this.closed = false;
    this.failError = null;
    this.eventCursor = 0;
    extension.__session = this;
    this.context = createContext(extension, this);
    this.done = new Promise((resolve) => {
      this._resolveDone = resolve;
    });
    this._onData = (chunk) => this._handleData(chunk);
    this._onEnd = () => this._handleEnd();
    this._onError = (error) => this._fail(error);
  }

  start() {
    if (typeof this.input.on === "function") {
      this.input.on("data", this._onData);
      this.input.on("end", this._onEnd);
      this.input.on("error", this._onError);
    }
    return this;
  }

  stop() {
    if (this.closed) return;
    this.closed = true;
    abortContextSignal(this.context, new Error("extension session stopped"));
    if (typeof this.input.off === "function") {
      this.input.off("data", this._onData);
      this.input.off("end", this._onEnd);
      this.input.off("error", this._onError);
    } else if (typeof this.input.removeListener === "function") {
      this.input.removeListener("data", this._onData);
      this.input.removeListener("end", this._onEnd);
      this.input.removeListener("error", this._onError);
    }
    this._rejectPending(new Error("extension session stopped"));
    this._resolveDone();
  }

  _handleData(chunk) {
    if (this.closed) return;
    try {
      this.decoder.push(chunk);
      while (true) {
        const payload = this.decoder.next();
        if (payload === null) break;
        this._handlePayload(payload);
      }
    } catch (error) {
      this._fail(error);
    }
  }

  _handleEnd() {
    if (this.closed) return;
    this.closed = true;
    abortContextSignal(this.context, new Error("extension input closed"));
    this._rejectPending(new Error("extension input closed"));
    this._resolveDone();
  }

  _fail(error) {
    this.failError = error;
    this.closed = true;
    abortContextSignal(this.context, error instanceof Error ? error : new Error(String(error)));
    this._rejectPending(error instanceof Error ? error : new Error(String(error)));
    this._resolveDone();
  }

  _rejectPending(error) {
    for (const pending of this.pendingCallbacks.values()) {
      clearTimeout(pending.timer);
      pending.reject(error);
    }
    this.pendingCallbacks.clear();
  }

  writeFrame(frame) {
    if (this.closed) return false;
    this.output.write(frame);
    return true;
  }

  writeMessage(message) {
    if (this.closed) return false;
    let frame;
    try {
      frame = encodeProtocolMessage(message);
    } catch {
      return false;
    }
    return this.writeFrame(frame);
  }

  notify(topic, payload) {
    if (this.closed) return false;
    if (!isToken(topic, 128)) return false;
    let body;
    try {
      body = typeof payload === "string" ? payload : JSON.stringify(payload ?? {});
    } catch {
      return false;
    }
    if (typeof body !== "string") return false;
    const id = this.nextNotificationId;
    const message = { version: PROTOCOL_V3, kind: "notification", id, topic, payload: body };
    try {
      const frame = encodeProtocolMessage(message, "extension notification");
      this.nextNotificationId += 1;
      return this.writeFrame(frame);
    } catch {
      return false;
    }
  }

  stream(id, seq, payload = "", final = false, error = "") {
    if (this.closed) return false;
    if (!Number.isInteger(id) || id <= 0) return false;
    let body;
    try {
      body = typeof payload === "string" ? payload : JSON.stringify(payload ?? "");
    } catch {
      return false;
    }
    if (typeof body !== "string") return false;
    const message = {
      version: PROTOCOL_V3,
      kind: "stream",
      id,
      seq,
      payload: body,
      final: Boolean(final),
      error: typeof error === "string" ? error : "",
    };
    try {
      const frame = encodeProtocolMessage(message, "extension stream");
      return this.writeFrame(frame);
    } catch {
      return false;
    }
  }

  callback(capability, operation, payload = {}, options = {}) {
    if (this.closed) return Promise.reject(new Error("extension session is closed"));
    const id = this.nextCallbackId;
    let body;
    let frame;
    try {
      body = typeof payload === "string" ? payload : JSON.stringify(payload ?? {});
      if (typeof body !== "string") throw new FrameError("extension callback payload is not serializable", "INVALID");
      const message = { version: PROTOCOL_V3, kind: "callback", id, capability, operation, payload: body };
      frame = encodeProtocolMessage(message, "extension callback");
    } catch (error) {
      return Promise.reject(error);
    }
    const timeoutOverride = typeof options === "number"
      ? options
      : options && typeof options.timeoutMs === "number"
        ? options.timeoutMs
        : 0;
    const timeoutMs = timeoutOverride > 0 ? Math.max(this.callbackTimeoutMs, timeoutOverride) : this.callbackTimeoutMs;
    this.nextCallbackId += 1;
    return new Promise((resolve, reject) => {
      const timer = setTimeout(() => {
        this.pendingCallbacks.delete(id);
        reject(new Error(`extension callback ${capability}.${operation} timed out`));
      }, timeoutMs);
      if (typeof timer.unref === "function") timer.unref();
      this.pendingCallbacks.set(id, { resolve, reject, timer });
      try {
        this.output.write(frame);
      } catch (error) {
        clearTimeout(timer);
        this.pendingCallbacks.delete(id);
        reject(error);
      }
    });
  }

  _handlePayload(payload) {
    let message;
    try {
      message = JSON.parse(payload.toString("utf8"));
    } catch {
      return;
    }
    if (!message || typeof message !== "object") return;
    if (message.kind === "callback_response") {
      const pending = this.pendingCallbacks.get(message.id);
      if (!pending) return;
      this.pendingCallbacks.delete(message.id);
      clearTimeout(pending.timer);
      pending.resolve(message);
      return;
    }
    if (message.kind === "cancel") return;
    if (message.kind === "notification" || message.kind === "response") return;
    if (typeof message.operation !== "string") return;
    this._handleRequest(message).catch(() => {});
  }

  async _handleRequest(message) {
    const requestVersion = message.version === 1 || message.version === 2 || message.version === 3 ? message.version : 1;
    if (typeof message.id !== "number" || !Number.isInteger(message.id) || message.id < 0) return;
    if (message.operation === "hello") {
      if (message.id !== 0) {
        this._sendResponse(requestVersion, message.id, false, "", "invalid extension handshake");
        return;
      }
      const capabilities = this.extension.resolveCapabilities();
      this.writeMessage({
        version: API_VERSION,
        id: 0,
        ok: true,
        payload: JSON.stringify(capabilities),
        error: "",
        protocol: PROTOCOL_V3,
      });
      return;
    }
    try {
      const result = await this._dispatch(message);
      if (result === RESPONSE_HANDLED) return;
      if (result && typeof result === "object" && typeof result.ok === "boolean" && ("payload" in result || "error" in result)) {
        this._sendResponse(
          requestVersion,
          message.id,
          result.ok,
          this._payloadText(result.payload),
          result.ok ? "" : String(result.error ?? ""),
        );
        return;
      }
      this._sendResponse(requestVersion, message.id, true, this._payloadText(result), "");
    } catch (error) {
      this._sendResponse(requestVersion, message.id, false, "", error instanceof Error ? error.message : String(error));
    }
  }

  _payloadText(value) {
    if (value === undefined || value === null) return "";
    if (typeof value === "string") return value;
    return JSON.stringify(value);
  }

  _sendResponse(version, id, ok, payload, error) {
    if (ok && error.length > 0) error = "";
    if (!ok && payload.length > 0) payload = "";
    const message = { version, id, ok, payload, error, protocol: version };
    let frame;
    try {
      frame = encodeProtocolMessage(message, "extension response");
    } catch {
      const fallback = {
        version,
        id,
        ok: false,
        payload: "",
        error: ok ? "extension response exceeds its payload bound" : boundedErrorMessage(error || "extension response exceeds its bound"),
        protocol: version,
      };
      try {
        frame = encodeProtocolMessage(fallback, "extension response");
      } catch {
        return;
      }
    }
    this.writeFrame(frame);
  }

  async _dispatchTickEvents(events) {
    if (!Array.isArray(events)) return;
    let maxSeq = null;
    for (const event of events.slice(0, MAX_EVENT_BATCH)) {
      if (!event || typeof event !== "object") continue;
      const topic = typeof event.topic === "string" ? event.topic : "";
      if (!isEventTopic(topic)) continue;
      if (Number.isInteger(event.seq) && event.seq >= 0) {
        maxSeq = maxSeq === null ? event.seq : Math.max(maxSeq, event.seq);
      }
      await dispatchLocalEvent(this.extension, topic, event.data ?? null, this.context);
    }
    if (maxSeq !== null && (typeof this.eventCursor !== "number" || maxSeq > this.eventCursor)) {
      this.eventCursor = maxSeq;
    }
  }

  async _pollHostEvents() {
    if (this.closed) return;
    let response;
    try {
      response = await this.callback("events", "poll", { after: this.eventCursor });
    } catch {
      return;
    }
    if (!response.ok) return;
    const parsed = parseJsonOr(response.payload, null);
    if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) return;
    if (typeof parsed.cursor === "number" || typeof parsed.cursor === "string") {
      this.eventCursor = parsed.cursor;
    }
    if (Array.isArray(parsed.events)) {
      let maxSeq = null;
      for (const event of parsed.events.slice(0, MAX_EVENT_BATCH)) {
        if (!event || typeof event !== "object") continue;
        const topic = typeof event.topic === "string" ? event.topic : "";
        if (!isEventTopic(topic)) continue;
        if (Number.isInteger(event.seq) && event.seq >= 0) {
          maxSeq = maxSeq === null ? event.seq : Math.max(maxSeq, event.seq);
        }
        await dispatchLocalEvent(this.extension, topic, event.data ?? null, this.context);
      }
      if ((typeof parsed.cursor !== "number" && typeof parsed.cursor !== "string") && maxSeq !== null) {
        this.eventCursor = maxSeq;
      }
    }
  }

  async _dispatch(message) {
    const capability = typeof message.capability === "string" ? message.capability : "";
    const operation = typeof message.operation === "string" ? message.operation : "";
    const payloadText = typeof message.payload === "string" ? message.payload : "";
    if (Buffer.byteLength(payloadText, "utf8") > MAX_MESSAGE_BYTES) {
      return { ok: false, payload: "", error: "extension request payload exceeds its bound" };
    }

    await flushHostRegistrations(this.extension, this);
    await flushPendingNamespaces(this.extension, this);

    const custom = this.extension.customHandlers.get(`${capability}/${operation}`);
    if (custom) {
      const parsed = parseJsonOr(payloadText, payloadText);
      const result = await custom(parsed, this.context, message);
      return result === undefined ? "" : result;
    }

    if (capability === "tools") {
      if (operation === "list") {
        const tools = [];
        for (const tool of this.extension.tools.values()) tools.push(toolDescriptorPayload(tool));
        return tools;
      }
      if (operation === "call") {
        const root = parseJsonOr(payloadText, null);
        if (!root || typeof root !== "object") {
          return { ok: false, payload: "", error: "invalid tools/call payload" };
        }
        const name = root.name;
        if (!isToken(name)) return { ok: false, payload: "", error: "unknown tool" };
        const tool = findExtensionTool(this.extension, name);
        if (!tool) return { ok: false, payload: "", error: "unknown tool" };
        const handler = tool.execute ?? tool.handler ?? tool.run ?? tool.call;
        if (typeof handler !== "function") {
          return { ok: false, payload: "", error: "tool is not executable" };
        }
        const args = plainObject(root.arguments) ?? {};
        const toolCallId = typeof root.toolCallId === "string"
          ? root.toolCallId
          : typeof root.id === "string"
            ? root.id
            : typeof root.callId === "string"
              ? root.callId
              : typeof root.tool_call_id === "string"
                ? root.tool_call_id
                : String(message.id ?? "");
        const signal = this.context.signal;
        const onUpdate = async (update) => {
          try {
            await this.callback("tools", "update", { tool: name, result: normalizeToolResult(update) });
          } catch {
            // Tool updates are best effort.
          }
        };
        const useNewSignature = handler.length >= 4
          || tool.executeSignature === "v2"
          || tool.executeSignature === "new"
          || tool.signature === "v2"
          || tool.signature === "new";
        let result;
        try {
          if (useNewSignature) {
            result = await handler(toolCallId, args, signal, onUpdate, this.context);
          } else {
            result = await handler(args, this.context, {
              name,
              requestId: message.id,
              toolCallId,
              signal,
              onUpdate,
            });
          }
        } catch (error) {
          result = {
            content: [{ type: "text", text: error instanceof Error ? error.message : String(error) }],
            isError: true,
          };
        }
        return normalizeToolResult(result);
      }
      if (operation === "prepare_arguments") {
        const root = parseJsonOr(payloadText, {}) ?? {};
        const toolName = typeof root.tool === "string" ? root.tool : typeof root.name === "string" ? root.name : "";
        const original = plainObject(root.arguments) ?? {};
        const tool = findExtensionTool(this.extension, toolName);
        const handler = tool && (tool.prepareArguments ?? tool.prepare_arguments);
        if (!tool || typeof handler !== "function") return { arguments: original };
        let prepared = await handler(original, this.context, { name: tool.name, tool });
        if (typeof prepared === "string") {
          const parsed = parseJsonOr(prepared, undefined);
          if (parsed === undefined) throw new Error("prepared arguments are invalid");
          prepared = parsed;
        }
        if (prepared === undefined || prepared === null) prepared = original;
        if (!plainObject(prepared)) throw new Error("prepared arguments must be an object");
        return { arguments: prepared };
      }
      if (operation === "prepare_loadout") {
        const root = parseJsonOr(payloadText, {}) ?? {};
        const toolName = typeof root.tool === "string" ? root.tool : typeof root.name === "string" ? root.name : "";
        const loadout = root.loadout ?? {};
        const tool = findExtensionTool(this.extension, toolName);
        const handler = tool && (tool.prepareLoadout ?? tool.prepare_loadout);
        if (!tool || typeof handler !== "function") return { descriptions: {}, hiddenDeclarations: [] };
        const result = await handler(loadout, this.context, { name: tool.name, tool });
        if (result === undefined || result === null) return { descriptions: {}, hiddenDeclarations: [] };
        if (typeof result === "string") return { descriptions: { [tool.name]: result }, hiddenDeclarations: [] };
        if (plainObject(result)) {
          return {
            descriptions: plainObject(result.descriptions)
              ?? plainObject(result.descriptionsByTool)
              ?? {},
            hiddenDeclarations: Array.isArray(result.hiddenDeclarations)
              ? result.hiddenDeclarations
              : Array.isArray(result.hidden_declarations)
                ? result.hidden_declarations
                : [],
          };
        }
        return { descriptions: {}, hiddenDeclarations: [] };
      }
      if (operation === "reaches_tools") {
        const root = parseJsonOr(payloadText, {}) ?? {};
        const toolName = typeof root.tool === "string" ? root.tool : typeof root.name === "string" ? root.name : "";
        const input = root.input;
        const tool = findExtensionTool(this.extension, toolName);
        let reaches = null;
        if (tool) {
          const handler = tool.reachesTools ?? tool.reaches_tools;
          if (typeof handler === "function") reaches = await handler(input, this.context, { name: tool.name, tool });
          else if (handler === "all") reaches = "all";
          else if (Array.isArray(handler)) reaches = handler;
          else if (tool.reachesToolsAll === true || tool.reaches_tools_all === true) reaches = "all";
          else if (tool.reaches === "all" || tool.reachesTools === "all" || tool.reaches_tools === "all") reaches = "all";
        }
        if (reaches === "all" || reaches === true) return { reaches: "all" };
        if (Array.isArray(reaches)) return { reaches: reaches.filter((item) => typeof item === "string") };
        return { reaches: [] };
      }
      if (operation === "direct_call_error") {
        const root = parseJsonOr(payloadText, {}) ?? {};
        const toolName = typeof root.tool === "string" ? root.tool : typeof root.name === "string" ? root.name : "";
        const callName = typeof root.name === "string" ? root.name : typeof root.callName === "string" ? root.callName : "";
        const loadout = root.loadout ?? {};
        const tool = findExtensionTool(this.extension, toolName);
        const handler = tool && (tool.directCallError ?? tool.direct_call_error);
        if (typeof handler !== "function") return {};
        const result = await handler(callName, loadout, this.context, { name: tool.name, tool, payload: root });
        if (typeof result === "string") return result.length > 0 ? { error: result } : {};
        if (plainObject(result)) {
          const message = result.error ?? result.message;
          if (typeof message === "string" && message.length > 0) return { error: message };
          return Object.keys(result).length > 0 ? result : {};
        }
        if (result === true) return { error: "direct call is not allowed" };
        return {};
      }
      if (operation === "update") {
        const root = parseJsonOr(payloadText, {}) ?? {};
        const toolName = typeof root.tool === "string" ? root.tool : typeof root.name === "string" ? root.name : "";
        const update = root.result !== undefined ? root.result : root.update !== undefined ? root.update : root;
        const listeners = this.toolUpdateListeners?.get(toolName);
        if (listeners) {
          for (const listener of [...listeners]) {
            try {
              await listener(update, root);
            } catch {
              // Tool update listeners are best effort.
            }
          }
        }
        return { ok: true };
      }
      return { ok: false, payload: "", error: "unsupported tools operation" };
    }

    if (capability === "commands") {
      if (operation === "list") {
        const list = this.extension.commandList.length > 0
          ? this.extension.commandList
          : [...this.extension.commands.values()];
        return list.map(commandDescriptorPayload);
      }
      if (operation === "call") {
        const root = parseJsonOr(payloadText, null);
        if (!root || typeof root !== "object") {
          return { ok: false, payload: "", error: "invalid commands/call payload" };
        }
        const name = root.name;
        if (typeof name !== "string" || name.length === 0) {
          return { ok: false, payload: "", error: "unknown command" };
        }
        const command = findExtensionCommand(this.extension, name);
        if (!command) return { ok: false, payload: "", error: "unknown command" };
        const handler =
          typeof command === "function" ? command : command.handler ?? command.execute ?? command.run;
        if (typeof handler !== "function") {
          return { ok: false, payload: "", error: "command is not executable" };
        }
        const args = typeof root.arguments === "string" ? root.arguments : String(root.arguments ?? "");
        const result = await handler(args, this.context, { name: command.name ?? name, requestId: message.id });
        return normalizeCommandResult(result);
      }
      if (operation === "argument_completions" || operation === "argumentCompletions"
          || operation === "getArgumentCompletions" || operation === "completions" || operation === "complete") {
        const root = parseJsonOr(payloadText, {}) ?? {};
        const name = typeof root.name === "string" ? root.name : typeof root.command === "string" ? root.command : "";
        const command = findExtensionCommand(this.extension, name);
        if (!command) return { items: [], completions: [] };
        const args = typeof root.arguments === "string"
          ? root.arguments
          : typeof root.args === "string"
            ? root.args
            : typeof root.prefix === "string"
              ? root.prefix
              : typeof root.text === "string"
                ? root.text
                : "";
        const handler = command.getArgumentCompletions ?? command.get_argument_completions;
        let result;
        if (typeof handler === "function") {
          result = await handler(args, this.context, root);
        } else if (Array.isArray(command.completions)) {
          const prefix = args.trim().toLowerCase();
          result = command.completions.filter(
            (item) => typeof item === "string" && (prefix.length === 0 || item.toLowerCase().startsWith(prefix)),
          );
        }
        let items = [];
        if (Array.isArray(result)) items = result;
        else if (typeof result === "string") items = [result];
        else if (plainObject(result)) {
          if (Array.isArray(result.items)) items = result.items;
          else if (Array.isArray(result.completions)) items = result.completions;
        }
        return { items, completions: items };
      }
      return { ok: false, payload: "", error: "unsupported commands operation" };
    }

    if (capability === "hooks") {
      const key = normalizeEventName(operation);
      const handlers = this.extension.hooks.get(key) ?? this.extension.hooks.get(operation) ?? [];
      if (handlers.length === 0) return { action: "allow" };
      const parsed = parseJsonOr(payloadText, payloadText);
      let decision = { action: "allow" };
      for (const handler of handlers) {
        const result = await handler(parsed, this.context, { operation });
        if (result && typeof result === "object") {
          if (typeof result.action === "string" && result.action !== "allow") return result;
          if (typeof result.action === "string") {
            decision = result;
            continue;
          }
          if (Object.keys(result).length > 0) decision = result;
        }
      }
      return decision;
    }

    if (capability === "providers") {
      if (operation === "models" || operation === "list" || operation === "refresh") {
        return await buildProvidersDocument(this.extension, this.context);
      }
      if (operation === "auth") {
        const root = parseJsonOr(payloadText, {}) ?? {};
        const id = providerIdFromPayload(root);
        const auth = await resolveProviderAuth(this.extension, id, this.context);
        if (!auth) throw new Error(`unknown provider: ${id}`);
        return auth;
      }
      if (operation === "login") {
        const root = parseJsonOr(payloadText, {}) ?? {};
        return await runProviderLogin(this.extension, this.context, root);
      }
      if (operation === "stream" || operation === "complete") {
        const root = parseJsonOr(payloadText, {}) ?? {};
        return await streamProviderResponse(this, message, this.extension, root, this.context);
      }
      if (operation === "unregister") {
        const root = parseJsonOr(payloadText, {}) ?? {};
        const id = providerIdFromPayload(root);
        if (!isToken(id, 128)) throw new Error("invalid provider name");
        this.extension.providers.delete(id);
        return { status: "unregistered", kind: "provider", name: id };
      }
      return { ok: false, payload: "", error: "unsupported providers operation" };
    }

    if (capability === "mcp") {
      if (operation === "servers" || operation === "list" || operation === "getMcpServers") {
        return this.extension.mcpServers.map((server) => mcpDeclarationPayload(server));
      }
      if (operation === "register") {
        const root = parseJsonOr(payloadText, {}) ?? {};
        if (!plainObject(root)) throw new Error("invalid MCP server definition");
        const entry = { ...root };
        if (!isToken(entry.name, 128)) throw new Error("invalid MCP server name");
        const index = this.extension.mcpServers.findIndex((server) => server.name === entry.name);
        if (index >= 0) this.extension.mcpServers[index] = entry;
        else this.extension.mcpServers.push(entry);
        return { status: "registered", name: entry.name };
      }
      if (operation === "unregister") {
        const root = parseJsonOr(payloadText, {}) ?? {};
        const name = typeof root === "string" ? root : typeof root.name === "string" ? root.name : "";
        if (!isToken(name, 128)) throw new Error("invalid MCP server name");
        this.extension.mcpServers = this.extension.mcpServers.filter((server) => server.name !== name);
        return { status: "unregistered", name };
      }
      return { ok: false, payload: "", error: "unsupported mcp operation" };
    }

    if (capability === "ui") {
      if (operation === "transform") {
        const payload = parseJsonOr(payloadText, null);
        if (!payload || typeof payload !== "object" || Array.isArray(payload)) {
          return { ok: false, payload: "", error: "invalid ui/transform payload" };
        }
        const target = typeof payload.target === "string" && payload.target.length > 0 ? payload.target : "markdown";
        if (target !== "markdown") {
          return { ok: false, payload: "", error: `unsupported ui transform target: ${target}` };
        }
        const name = typeof payload.name === "string" && payload.name.length > 0 ? payload.name : "markdown";
        const entry = this.extension.markdownTransformers.get(name);
        if (!entry) {
          return { ok: false, payload: "", error: `unknown markdown transformer: ${name}` };
        }
        let transformer = entry.transformer;
        if (transformer && typeof transformer === "object") {
          transformer = transformer.transform ?? transformer.render ?? transformer.handler ?? transformer.execute;
        }
        if (typeof transformer !== "function") {
          return { ok: false, payload: "", error: `markdown transformer ${name} is not executable` };
        }
        const inputText = typeof payload.text === "string"
          ? payload.text
          : payload.text === undefined || payload.text === null
            ? ""
            : String(payload.text);
        const messageTypes = entry.options?.messageTypes ?? entry.options?.message_types;
        if (Array.isArray(messageTypes) && messageTypes.length > 0) {
          const messageType = payload.messageType ?? payload.message_type ?? payload.type ?? payload.role;
          if (typeof messageType === "string" && messageType.length > 0 && !messageTypes.includes(messageType)) {
            return { text: inputText };
          }
        }
        let transformed;
        try {
          transformed = await transformer(inputText, this.context, payload);
        } catch (error) {
          return { ok: false, payload: "", error: errorMessage(error) };
        }
        if (typeof transformed !== "string") {
          return { ok: false, payload: "", error: `markdown transformer ${name} must return a string` };
        }
        return { text: boundUtf8(transformed, MAX_MARKDOWN_OUTPUT_BYTES) };
      }
      if (operation === "render") {
        const payload = parseJsonOr(payloadText, {}) ?? {};
        const payloadKind = typeof payload.kind === "string" && payload.kind.length > 0 ? payload.kind : null;
        const kind = payloadKind && UI_DOCUMENT_KINDS.has(payloadKind)
          ? payloadKind
          : payload.target === "component"
            ? "component"
            : "notification";
        const prefetchRequest = payloadKind === "renderer";
        const requestedTarget = typeof payload.target === "string" ? payload.target : "";
        const requestedName = typeof payload.name === "string" ? payload.name : "";
        const toolRendererRequested = requestedTarget === "tool" || payloadKind === "tool"
          || (typeof payload.tool === "string" && !requestedTarget);
        if (toolRendererRequested && this.extension.toolRenderers.length > 0) {
          const toolName = typeof payload.tool === "string" ? payload.tool : requestedName;
          const resolved = await resolveToolRenderer(
            this.extension,
            toolName,
            payload,
            this.context,
            { kind, tool: toolName },
          );
          if (resolved !== null && resolved !== undefined) {
            if (prefetchRequest) {
              const base = plainObject(resolved) ?? {};
              const doc = {
                ...base,
                version: 1,
                kind: "renderer",
                renderer: {
                  target: "tool",
                  name: toolName,
                  capability: "ui",
                  operation: "render",
                  extension: this.extension.extensionId ?? "",
                },
              };
              if (!isToken(doc.id, 64)) doc.id = "rend1";
              if (typeof doc.title !== "string") doc.title = "";
              if (typeof doc.text !== "string") doc.text = "";
              if (!Array.isArray(doc.children)) doc.children = [];
              return doc;
            }
            return ensureUiDocument(resolved, kind, payload, this.extension);
          }
        }
        let renderer = null;
        let document = null;
        if (prefetchRequest) {
          const choice = selectPrefetchRenderer(this.extension, payload);
          if (choice && choice.staticDoc) {
            document = rendererPrefetchDocument(choice.renderer, this.extension, choice.staticDoc);
          } else if (choice && choice.markdownName) {
            document = markdownPrefetchDocument(choice.markdownName, this.extension);
          } else if (choice && choice.renderer) {
            renderer = choice.renderer;
          }
        } else {
          let bestScore = 0;
          for (const candidate of this.extension.renderers) {
            const score = rendererMatchScore(candidate, payload);
            if (score > bestScore) {
              renderer = candidate;
              bestScore = score;
            }
          }
        }
        if (renderer && document === null) {
          const handler = renderer.render ?? renderer.handler ?? renderer.execute;
          if (typeof handler === "function") {
            document = await handler(payload, this.context, { kind });
          } else if (renderer.document !== undefined) {
            document = cloneJson(renderer.document);
          } else if (renderer.doc !== undefined) {
            document = cloneJson(renderer.doc);
          }
        }
        return ensureUiDocument(document, kind, payload, this.extension);
      }
      if (operation === "autocomplete") {
        const payload = parseJsonOr(payloadText, {}) ?? {};
        const result = await dispatchAutocomplete(this.extension, payload, this.context);
        return result === null ? "null" : result;
      }
      if (operation === "applyCompletion") {
        const payload = parseJsonOr(payloadText, {}) ?? {};
        return await dispatchApplyCompletion(this.extension, payload, this.context);
      }
      if (operation === "shouldTriggerFileCompletion") {
        const payload = parseJsonOr(payloadText, {}) ?? {};
        return await dispatchShouldTriggerFileCompletion(this.extension, payload, this.context);
      }
      if (operation === "terminal_input") {
        const payload = parseJsonOr(payloadText, {}) ?? {};
        const data = typeof payload.data === "string" ? payload.data : typeof payload.input === "string" ? payload.input : "";
        let consume = false;
        for (const handler of [...this.extension.terminalInputHandlers]) {
          let result;
          try {
            result = await handler(data, this.context, { ...payload, data });
          } catch {
            continue;
          }
          if (result === true) {
            consume = true;
            break;
          }
          if (plainObject(result)) {
            if (result.consume === true) {
              consume = true;
              break;
            }
            if (result.stop === true) break;
          }
        }
        return { consume };
      }
      if (operation === "custom") {
        const payload = parseJsonOr(payloadText, {}) ?? {};
        const source = payload.document !== undefined ? payload.document : payload;
        return await normalizeCustomUiDocument(source, this.extension, this.context);
      }
      return { ok: false, payload: "", error: "unsupported ui operation" };
    }

    if (capability === "runtime") {
      if (operation === "tick") {
        const parsed = parseJsonOr(payloadText, {}) ?? {};
        const payload = parsed && typeof parsed === "object" && !Array.isArray(parsed) ? parsed : {};
        await this._dispatchTickEvents(payload.events);
        if (this.extension.eventHandlers.size > 0 || this.extension.capabilities.includes("events")) {
          await this._pollHostEvents();
        }
        let last;
        for (const handler of this.extension.tickHandlers) {
          last = await handler(payload, this.context, { requestId: message.id });
        }
        return last === undefined ? { ok: true } : last;
      }
      if (operation === "events" || operation === "poll") {
        await this._pollHostEvents();
        return { ok: true };
      }
      return { ok: false, payload: "", error: "unsupported runtime operation" };
    }

    if (!capability) return { ok: false, payload: "", error: "unsupported capability" };
    return { ok: false, payload: "", error: "unsupported capability" };
  }
}

export function asExtension(api) {
  if (api && api.__harnessExtension === true) return api;
  return defineExtension(api ?? {});
}

export function createExtensionServer(api, options = {}) {
  const extension = asExtension(api);
  return new ExtensionSession(extension, options).start();
}

export function serveExtension(api, options = {}) {
  return createExtensionServer(api, options);
}

export default {
  API_VERSION,
  PROTOCOL_V2,
  PROTOCOL_V3,
  FRAME_MAGIC,
  FRAME_VERSION,
  FRAME_HEADER_BYTES,
  MAX_FRAME_PAYLOAD,
  MAX_MESSAGE_BYTES,
  MAX_CONTROL_BYTES,
  ACTION_OPERATIONS,
  REGISTRY_KINDS,
  FrameError,
  FrameDecoder,
  ExtensionSession,
  crc32c,
  encodeFrame,
  decodeFrame,
  defineExtension,
  defineTool,
  createExtensionState,
  createContext,
  createExtensionServer,
  serveExtension,
  normalizeEventName,
};
