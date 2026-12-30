#!/usr/bin/env node
// HarneSSS extension template: dependency-free plain Node ESM (Node >= 18, no
// package imports) speaking protocol v3 with an API version 3 manifest.
const CAPABILITIES = ["tools", "commands", "hooks"];
const PROTOCOL_V3 = 3;

function crc32c(buf) {
  let crc = 0xffffffff;
  for (let i = 0; i < buf.length; i++) {
    crc ^= buf[i];
    for (let b = 0; b < 8; b++) {
      crc = (crc >>> 1) ^ ((crc & 1) ? 0x82f63b78 : 0);
    }
  }
  return (crc ^ 0xffffffff) >>> 0;
}

function frame(payload) {
  const header = Buffer.alloc(20);
  header.write("HNS1", 0, "ascii");
  header[4] = 1;
  header.writeBigUInt64LE(BigInt(payload.length), 8);
  header.writeUInt32LE(crc32c(payload), 16);
  return Buffer.concat([header, payload]);
}

function send(obj) {
  process.stdout.write(frame(Buffer.from(JSON.stringify(obj), "utf8")));
}

function respond(id, payload, ok, error) {
  send({ version: PROTOCOL_V3, id, ok, payload: payload || "", error: error || "", protocol: PROTOCOL_V3 });
}

function echoTool() {
  return {
    name: "echo_text",
    label: "Echo text",
    description: "Echo text from the TypeScript template plugin",
    parameters: {
      type: "object",
      properties: { text: { type: "string", minLength: 1 } },
      required: ["text"],
      additionalProperties: false,
    },
    annotations: { readOnlyHint: true },
  };
}

function parsePayload(text) {
  try {
    const value = JSON.parse(text);
    return value && typeof value === "object" && !Array.isArray(value) ? value : null;
  } catch (_) {
    return null;
  }
}

function handle(request) {
  if (!request || typeof request !== "object") { return; }
  if (typeof request.kind === "string" && request.kind !== "request") { return; }
  if (typeof request.operation !== "string") { return; }
  const id = request.id || 0;
  if (request.operation === "hello") {
    if (id !== 0) { respond(0, "", false, "invalid extension handshake"); return; }
    send({ version: 1, id: 0, ok: true, payload: JSON.stringify(CAPABILITIES), error: "", protocol: PROTOCOL_V3 });
    return;
  }
  if (request.capability === "tools") {
    if (request.operation === "list") {
      respond(id, JSON.stringify([echoTool()]), true, "");
      return;
    }
    if (request.operation === "call") {
      const root = parsePayload(request.payload || "{}");
      if (!root || root.name !== "echo_text") { respond(id, "", false, "unknown tool"); return; }
      const args = root.arguments && typeof root.arguments === "object" ? root.arguments : {};
      if (typeof args.text !== "string" || args.text.length === 0) {
        respond(id, "", false, "text is required");
        return;
      }
      const result = {
        content: [{ type: "text", text: "template:" + args.text }],
        isError: false,
      };
      respond(id, JSON.stringify(result), true, "");
      return;
    }
    respond(id, "", false, "unsupported tools operation");
    return;
  }
  if (request.capability === "commands") {
    if (request.operation !== "call") { respond(id, "", false, "unsupported commands operation"); return; }
    const root = parsePayload(request.payload || "{}");
    if (!root || root.name !== "echo") { respond(id, "", false, "unknown command"); return; }
    const args = typeof root.arguments === "string" ? root.arguments : "";
    respond(id, JSON.stringify({ action: "prompt", text: "template prompt: " + args }), true, "");
    return;
  }
  if (request.capability === "hooks") {
    const payload = parsePayload(request.payload || "{}");
    if (payload && payload.text === "deny") {
      respond(id, JSON.stringify({ action: "deny", reason: "denied by ts-plugin-template" }), true, "");
    } else {
      respond(id, JSON.stringify({ action: "allow" }), true, "");
    }
    return;
  }
  respond(id, "", false, "unsupported capability");
}

let pending = Buffer.alloc(0);
process.stdin.on("data", function (chunk) {
  pending = Buffer.concat([pending, chunk]);
  while (pending.length >= 20) {
    if (pending.toString("ascii", 0, 4) !== "HNS1" || pending[4] !== 1) { process.exit(2); }
    const length = Number(pending.readBigUInt64LE(8));
    if (length > 64 * 1024 * 1024) { process.exit(2); }
    const total = 20 + length;
    if (pending.length < total) { break; }
    const body = pending.subarray(20, total);
    if (crc32c(body) !== pending.readUInt32LE(16)) { process.exit(2); }
    pending = pending.subarray(total);
    let request = null;
    try { request = JSON.parse(body.toString("utf8")); } catch (_) { process.exit(2); }
    handle(request);
  }
});
process.stdin.on("end", function () { process.exit(0); });
