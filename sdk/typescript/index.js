import process from "node:process";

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
  "model.set",
  "thinking.set",
  "tools.setActive",
  "tools.execute",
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

function registryToolPayload(source) {
  const parameters = source.parameters ?? source.inputSchema ?? source.schema;
  const payload = {
    description: typeof source.description === "string" ? source.description : "",
    parameters: plainObject(parameters) ?? defaultToolParameters(),
  };
  if (typeof source.idempotent === "boolean") payload.idempotent = source.idempotent;
  const annotations = plainObject(source.annotations);
  if (annotations) {
    const normalized = {};
    if (typeof annotations.readOnlyHint === "boolean") normalized.readOnlyHint = annotations.readOnlyHint;
    if (typeof annotations.idempotentHint === "boolean") normalized.idempotentHint = annotations.idempotentHint;
    if (Object.keys(normalized).length > 0) payload.annotations = normalized;
  }
  if (typeof source.defaultActive === "boolean") payload.defaultActive = source.defaultActive;
  return payload;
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

function normalizeToolResult(result) {
  if (result === undefined || result === null) {
    return { content: [], isError: false };
  }
  if (typeof result === "string") {
    return { content: [{ type: "text", text: result }], isError: false };
  }
  if (typeof result === "object") {
    if (Array.isArray(result.content)) {
      const envelope = { ...result };
      if (typeof envelope.isError !== "boolean") envelope.isError = false;
      return envelope;
    }
    if (typeof result.text === "string") {
      return {
        content: [{ type: "text", text: result.text }],
        isError: Boolean(result.isError),
      };
    }
    return {
      content: [{ type: "text", text: JSON.stringify(result) }],
      structuredContent: result,
      isError: false,
    };
  }
  return { content: [{ type: "text", text: String(result) }], isError: false };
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

export function createExtensionState() {
  const extension = {
    __harnessExtension: true,
    extensionId: "",
    capabilities: [],
    explicitCapabilities: false,
    tools: new Map(),
    commands: new Map(),
    providers: new Map(),
    mcpServers: [],
    renderers: [],
    shortcuts: [],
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
    if (Array.isArray(event)) {
      for (const item of event) extension.on(item, handler);
      return extension;
    }
    const handlers = Array.isArray(handler) ? handler : [handler];
    if (handlers.length === 0 || handlers.some((item) => typeof item !== "function")) {
      throw new TypeError("extension event handler must be a function");
    }
    const key = normalizeEventName(event);
    if (!extension.hooks.has(key)) extension.hooks.set(key, []);
    extension.hooks.get(key).push(...handlers);
    return extension;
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
    let definition;
    if (typeof nameOrDefinition === "string") {
      definition =
        typeof maybeExecute === "function"
          ? { name: nameOrDefinition, execute: maybeExecute }
          : { name: nameOrDefinition, ...(maybeExecute && typeof maybeExecute === "object" ? maybeExecute : {}) };
    } else if (nameOrDefinition && typeof nameOrDefinition === "object") {
      definition = { ...nameOrDefinition };
    } else {
      throw new TypeError("invalid tool definition");
    }
    if (!isToken(definition.name)) throw new Error("invalid extension tool name");
    if (typeof definition.description !== "string") definition.description = "";
    const parameters = definition.parameters ?? definition.inputSchema ?? definition.schema;
    definition.parameters =
      parameters && typeof parameters === "object" && !Array.isArray(parameters) ? parameters : defaultToolParameters();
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
    if (!Array.isArray(definition.completions)) definition.completions = [];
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
    extension.mcpServers.push(entry);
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
    extension.shortcuts.push({ ...definition });
    return extension;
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
    if (extension.markdownTransformers.size > 0) add("ui");
    if (extension.explicitCapabilities) {
      extension.capabilities = caps;
      return extension.capabilities;
    }
    if (extension.tools.size > 0) add("tools");
    if (extension.commands.size > 0) add("commands");
    if (extension.hooks.size > 0) add("hooks");
    if (extension.providers.size > 0) add("providers");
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
  const ctx = {
    cwd: process.cwd(),
    workspace: process.cwd(),
    extensionId: extension.extensionId ?? "",
    permissionMode: "",
    projectTrusted: false,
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
      if (typeof parsed.project_trusted === "boolean") ctx.projectTrusted = parsed.project_trusted;
      return parsed;
    },
    ui: {
      async select(title, options = []) {
        const values = Array.isArray(options) ? options.map((value) => String(value)) : [];
        return uiCallbackResult(await session.callback("ui", "select", { title: String(title ?? ""), options: values }));
      },
      async confirm(title, message = "") {
        return uiCallbackResult(
          await session.callback("ui", "confirm", { title: String(title ?? ""), message: String(message ?? "") }),
        );
      },
      async input(title, placeholder = "") {
        return uiCallbackResult(
          await session.callback("ui", "input", { title: String(title ?? ""), placeholder: String(placeholder ?? "") }),
        );
      },
      async editor(title, prefill = "") {
        return uiCallbackResult(
          await session.callback("ui", "editor", { title: String(title ?? ""), prefill: String(prefill ?? "") }),
        );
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
  async function invoke(operation, payload = {}) {
    if (operation !== "settings.get" && !ACTION_OPERATIONS.includes(operation)) {
      throw new Error(`unsupported action operation: ${operation}`);
    }
    if (!printableString(operation, 128)) throw new Error("invalid action operation");
    const body = payload && typeof payload === "object" && !Array.isArray(payload) ? payload : {};
    const response = await session.callback("action", operation, body);
    if (!response.ok) throw new Error(response.error || `action ${operation} failed`);
    return parseJsonOr(response.payload, { status: "ok" }) ?? { status: "ok" };
  }

  const callable = (operation, payload = {}) => invoke(operation, payload);
  const action = Object.assign(callable, {
    invoke,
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
    },
    model: { set: (payload = {}) => invoke("model.set", payload) },
    thinking: { set: (payload = {}) => invoke("thinking.set", payload) },
    tools: {
      setActive: (payload = {}) => invoke("tools.setActive", payload),
      execute: (payload = {}) => invoke("tools.execute", payload),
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
    this._rejectPending(new Error("extension input closed"));
    this._resolveDone();
  }

  _fail(error) {
    this.failError = error;
    this.closed = true;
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

  callback(capability, operation, payload = {}) {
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
    this.nextCallbackId += 1;
    return new Promise((resolve, reject) => {
      const timer = setTimeout(() => {
        this.pendingCallbacks.delete(id);
        reject(new Error(`extension callback ${capability}.${operation} timed out`));
      }, this.callbackTimeoutMs);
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
        for (const tool of this.extension.tools.values()) {
          tools.push({
            name: tool.name,
            description: typeof tool.description === "string" ? tool.description : "",
            parameters: tool.parameters ?? defaultToolParameters(),
          });
        }
        return tools;
      }
      if (operation === "call") {
        const root = parseJsonOr(payloadText, null);
        if (!root || typeof root !== "object") {
          return { ok: false, payload: "", error: "invalid tools/call payload" };
        }
        const name = root.name;
        if (!isToken(name)) return { ok: false, payload: "", error: "unknown tool" };
        const tool = this.extension.tools.get(name);
        if (!tool) return { ok: false, payload: "", error: "unknown tool" };
        const handler = tool.execute ?? tool.handler ?? tool.run ?? tool.call;
        if (typeof handler !== "function") {
          return { ok: false, payload: "", error: "tool is not executable" };
        }
        const args = root.arguments && typeof root.arguments === "object" ? root.arguments : {};
        let result;
        try {
          result = await handler(args, this.context, { name, requestId: message.id });
        } catch (error) {
          result = {
            content: [{ type: "text", text: error instanceof Error ? error.message : String(error) }],
            isError: true,
          };
        }
        return normalizeToolResult(result);
      }
      return { ok: false, payload: "", error: "unsupported tools operation" };
    }

    if (capability === "commands") {
      if (operation === "list") {
        const commands = [];
        for (const command of this.extension.commands.values()) {
          commands.push({
            name: command.name,
            description: typeof command.description === "string" ? command.description : "",
            argument_hint: typeof command.argument_hint === "string" ? command.argument_hint : "",
            completions: Array.isArray(command.completions) ? command.completions.map(String) : [],
          });
        }
        return commands;
      }
      if (operation === "call") {
        const root = parseJsonOr(payloadText, null);
        if (!root || typeof root !== "object") {
          return { ok: false, payload: "", error: "invalid commands/call payload" };
        }
        const name = root.name;
        if (!isToken(name)) return { ok: false, payload: "", error: "unknown command" };
        const command = this.extension.commands.get(name);
        if (!command) return { ok: false, payload: "", error: "unknown command" };
        const handler =
          typeof command === "function" ? command : command.handler ?? command.execute ?? command.run;
        if (typeof handler !== "function") {
          return { ok: false, payload: "", error: "command is not executable" };
        }
        const args = typeof root.arguments === "string" ? root.arguments : String(root.arguments ?? "");
        const result = await handler(args, this.context, { name, requestId: message.id });
        return normalizeCommandResult(result);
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
      if (operation === "models") {
        const providers = {};
        for (const [id, definition] of this.extension.providers.entries()) {
          const entry = {};
          if (definition.baseUrl !== undefined) entry.baseUrl = definition.baseUrl;
          if (definition.api !== undefined) entry.api = definition.api;
          if (definition.models !== undefined) entry.models = stripFunctions(definition.models);
          providers[id] = entry;
        }
        return { providers };
      }
      return { ok: false, payload: "", error: "unsupported providers operation" };
    }

    if (capability === "mcp") {
      if (operation === "servers") {
        return this.extension.mcpServers.map((server) => stripFunctions(server));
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
  createExtensionState,
  createContext,
  createExtensionServer,
  serveExtension,
  normalizeEventName,
};
