export const API_VERSION: 1;
export const PROTOCOL_V2: 2;
export const PROTOCOL_V3: 3;
export const FRAME_MAGIC: "HNS1";
export const FRAME_VERSION: 1;
export const FRAME_HEADER_BYTES: 20;
export const MAX_FRAME_PAYLOAD: number;
export const MAX_MESSAGE_BYTES: number;
export const MAX_CONTROL_BYTES: number;
export const ACTION_OPERATIONS: readonly string[];
export const REGISTRY_KINDS: readonly string[];

export class FrameError extends Error {
  code: string;
  constructor(message: string, code: string);
}

export function crc32c(bytes: Buffer | Uint8Array): number;
export function encodeFrame(value: unknown, options?: { maxPayload?: number }): Buffer;
export function decodeFrame(
  buffer: Buffer | Uint8Array,
  options?: { maxPayload?: number },
): { payload: Buffer; consumed: number } | null;

export class FrameDecoder {
  maxPayload: number;
  buffer: Buffer;
  constructor(options?: { maxPayload?: number });
  push(chunk: Buffer | Uint8Array | string): void;
  next(): Buffer | null;
}

export interface UiContext {
  select(title: string, options?: string[]): Promise<unknown>;
  confirm(title: string, message?: string): Promise<unknown>;
  input(title: string, placeholder?: string): Promise<unknown>;
  editor(title: string, prefill?: string): Promise<unknown>;
  notify(message: string, type?: string): boolean;
  setStatus(key: string, text: string): boolean;
  setWidget(key: string, lines: string[] | string): boolean;
  setHeader(lines: string[] | string): boolean;
  setFooter(lines: string[] | string): boolean;
  setTitle(title: string): boolean;
  setEditorText(text: string): boolean;
  pasteToEditor(text: string): boolean;
}

export interface QueuedActionResponse {
  status: string;
  id?: number;
  [key: string]: unknown;
}

export interface ActionContext {
  (operation: string, payload?: Record<string, unknown>): Promise<QueuedActionResponse>;
  invoke(operation: string, payload?: Record<string, unknown>): Promise<QueuedActionResponse>;
  session: {
    compact(payload?: Record<string, unknown>): Promise<QueuedActionResponse>;
    new(payload?: Record<string, unknown>): Promise<QueuedActionResponse>;
    switch(payload?: Record<string, unknown>): Promise<QueuedActionResponse>;
    fork(payload?: Record<string, unknown>): Promise<QueuedActionResponse>;
    navigateTree(payload?: Record<string, unknown>): Promise<QueuedActionResponse>;
    rename(payload?: Record<string, unknown>): Promise<QueuedActionResponse>;
    label(payload?: Record<string, unknown>): Promise<QueuedActionResponse>;
    appendEntry(payload?: Record<string, unknown>): Promise<QueuedActionResponse>;
    appendUsage(payload?: Record<string, unknown>): Promise<QueuedActionResponse>;
    abort(payload?: Record<string, unknown>): Promise<QueuedActionResponse>;
    reload(payload?: Record<string, unknown>): Promise<QueuedActionResponse>;
  };
  model: { set(payload?: Record<string, unknown>): Promise<QueuedActionResponse> };
  thinking: { set(payload?: Record<string, unknown>): Promise<QueuedActionResponse> };
  tools: {
    setActive(payload?: Record<string, unknown>): Promise<QueuedActionResponse>;
    execute(payload?: Record<string, unknown>): Promise<QueuedActionResponse>;
  };
  process: { exec(payload?: Record<string, unknown>): Promise<QueuedActionResponse> };
  settings: { get(): Promise<Record<string, unknown>> };
  getSettings(): Promise<Record<string, unknown>>;
}

export interface HostContext {
  cwd: string;
  workspace: string;
  sessionName?: string;
  sessionFile?: string;
  provider?: string;
  model?: string;
  thinking?: string;
  hasUI?: boolean;
  tools?: string[];
  extension?: string;
  extensionId?: string;
  permission_mode?: string;
  project_trusted?: boolean;
  [key: string]: unknown;
}

export interface ExtensionContext {
  cwd: string;
  workspace: string;
  extensionId: string;
  permissionMode: string;
  projectTrusted: boolean;
  getContext(): Promise<HostContext>;
  ui: UiContext;
  action: ActionContext;
  registryRegister(kind: string, nameOrDefinition: string | Record<string, unknown>, definition?: Record<string, unknown>): Promise<Record<string, unknown>>;
  registryUnregister(kind: string, name: string): Promise<Record<string, unknown>>;
  registry: {
    register(kind: string, nameOrDefinition: string | Record<string, unknown>, definition?: Record<string, unknown>): Promise<Record<string, unknown>>;
    unregister(kind: string, name: string): Promise<Record<string, unknown>>;
  };
  registerTool(nameOrDefinition: string | Record<string, unknown>, definition?: Record<string, unknown>): Promise<Record<string, unknown>>;
  registerCommand(nameOrDefinition: string | Record<string, unknown>, definition?: Record<string, unknown>): Promise<Record<string, unknown>>;
  registerShortcut(nameOrDefinition: string | Record<string, unknown>, definition?: Record<string, unknown>): Promise<Record<string, unknown>>;
  registerProvider(nameOrDefinition: string | Record<string, unknown>, definition?: Record<string, unknown>): Promise<Record<string, unknown>>;
  registerMcpServer(nameOrDefinition: string | Record<string, unknown>, definition?: Record<string, unknown>): Promise<Record<string, unknown>>;
  registerRenderer(nameOrDefinition: string | Record<string, unknown>, definition?: Record<string, unknown>): Promise<Record<string, unknown>>;
  unregisterTool(name: string): Promise<Record<string, unknown>>;
  unregisterCommand(name: string): Promise<Record<string, unknown>>;
  unregisterShortcut(name: string): Promise<Record<string, unknown>>;
  unregisterProvider(name: string): Promise<Record<string, unknown>>;
  unregisterMcpServer(name: string): Promise<Record<string, unknown>>;
  unregisterRenderer(name: string): Promise<Record<string, unknown>>;
}

export type HookHandler = (
  payload: unknown,
  ctx: ExtensionContext,
  meta?: Record<string, unknown>,
) => unknown | Promise<unknown>;

export interface ToolDefinition {
  name: string;
  description?: string;
  parameters?: Record<string, unknown>;
  inputSchema?: Record<string, unknown>;
  schema?: Record<string, unknown>;
  execute?: (args: Record<string, unknown>, ctx: ExtensionContext, meta?: Record<string, unknown>) => unknown | Promise<unknown>;
  handler?: (args: Record<string, unknown>, ctx: ExtensionContext, meta?: Record<string, unknown>) => unknown | Promise<unknown>;
  run?: (args: Record<string, unknown>, ctx: ExtensionContext, meta?: Record<string, unknown>) => unknown | Promise<unknown>;
  call?: (args: Record<string, unknown>, ctx: ExtensionContext, meta?: Record<string, unknown>) => unknown | Promise<unknown>;
}

export interface CommandDefinition {
  name?: string;
  description?: string;
  argumentHint?: string;
  argument_hint?: string;
  completions?: string[];
  handler?: (args: string, ctx: ExtensionContext, meta?: Record<string, unknown>) => unknown | Promise<unknown>;
  execute?: (args: string, ctx: ExtensionContext, meta?: Record<string, unknown>) => unknown | Promise<unknown>;
  run?: (args: string, ctx: ExtensionContext, meta?: Record<string, unknown>) => unknown | Promise<unknown>;
}

export interface ProviderDefinition {
  id?: string;
  name?: string;
  [key: string]: unknown;
}

export interface McpServerDefinition {
  name: string;
  [key: string]: unknown;
}

export interface RendererDefinition {
  kind?: string;
  target?: string;
  name?: string;
  document?: unknown;
  doc?: unknown;
  render?: (payload: Record<string, unknown>, ctx: ExtensionContext, meta?: Record<string, unknown>) => unknown | Promise<unknown>;
  handler?: (payload: Record<string, unknown>, ctx: ExtensionContext, meta?: Record<string, unknown>) => unknown | Promise<unknown>;
  [key: string]: unknown;
}

export interface ExtensionAPI {
  readonly __harnessExtension: true;
  extensionId: string;
  capabilities: string[];
  tools: Map<string, ToolDefinition>;
  commands: Map<string, CommandDefinition>;
  providers: Map<string, ProviderDefinition>;
  mcpServers: McpServerDefinition[];
  renderers: RendererDefinition[];
  shortcuts: Record<string, unknown>[];
  hooks: Map<string, HookHandler[]>;
  tickHandlers: Array<(payload: Record<string, unknown>, ctx: ExtensionContext, meta?: Record<string, unknown>) => unknown | Promise<unknown>>;
  customHandlers: Map<string, (payload: unknown, ctx: ExtensionContext, request?: unknown) => unknown | Promise<unknown>>;
  on(event: string | string[], handler: HookHandler | HookHandler[]): ExtensionAPI;
  onTick(handler: (payload: Record<string, unknown>, ctx: ExtensionContext, meta?: Record<string, unknown>) => unknown | Promise<unknown>): ExtensionAPI;
  handle(route: string, handler: (payload: unknown, ctx: ExtensionContext, request?: unknown) => unknown | Promise<unknown>): ExtensionAPI;
  registerTool(definition: ToolDefinition): ExtensionAPI;
  registerTool(name: string, handler: ToolDefinition["execute"] | Omit<ToolDefinition, "name">): ExtensionAPI;
  registerCommand(definition: CommandDefinition): ExtensionAPI;
  registerCommand(name: string, handler: CommandDefinition["handler"] | Omit<CommandDefinition, "name">): ExtensionAPI;
  registerProvider(definition: ProviderDefinition): ExtensionAPI;
  registerProvider(id: string, definition?: ProviderDefinition): ExtensionAPI;
  registerMcpServer(definition: McpServerDefinition): ExtensionAPI;
  registerRenderer(definition: RendererDefinition): ExtensionAPI;
  registerShortcut(definition: Record<string, unknown>): ExtensionAPI;
  resolveCapabilities(): string[];
}

export interface ExtensionSpec {
  capabilities?: string[];
  extensionId?: string;
  id?: string;
  events?: Record<string, HookHandler | HookHandler[]>;
  hooks?: Record<string, HookHandler | HookHandler[]>;
  on?: Record<string, HookHandler | HookHandler[]>;
  tools?: ToolDefinition[] | Record<string, ToolDefinition | ToolDefinition["execute"]>;
  commands?: CommandDefinition[] | Record<string, CommandDefinition | CommandDefinition["handler"]>;
  providers?: ProviderDefinition[] | Record<string, ProviderDefinition>;
  mcpServers?: McpServerDefinition[] | Record<string, Omit<McpServerDefinition, "name">>;
  mcp_servers?: McpServerDefinition[] | Record<string, Omit<McpServerDefinition, "name">>;
  renderers?: RendererDefinition[] | Record<string, Omit<RendererDefinition, "name">>;
  shortcuts?: Record<string, unknown>[];
  handlers?: Record<string, (payload: unknown, ctx: ExtensionContext, request?: unknown) => unknown | Promise<unknown>>;
  tick?: (payload: Record<string, unknown>, ctx: ExtensionContext) => unknown | Promise<unknown>;
  onTick?: (payload: Record<string, unknown>, ctx: ExtensionContext) => unknown | Promise<unknown>;
  setup?: (api: ExtensionAPI) => void;
  activate?: (api: ExtensionAPI) => void;
}

export function createExtensionState(): ExtensionAPI;
export function defineExtension(spec?: ExtensionSpec | ((api: ExtensionAPI) => void)): ExtensionAPI;
export function asExtension(api: ExtensionAPI | ExtensionSpec | ((api: ExtensionAPI) => void)): ExtensionAPI;
export function normalizeEventName(event: string): string;

export interface ReadableLike {
  on(event: string, listener: (...args: unknown[]) => void): unknown;
  off?(event: string, listener: (...args: unknown[]) => void): unknown;
  removeListener?(event: string, listener: (...args: unknown[]) => void): unknown;
}

export interface WritableLike {
  write(chunk: Buffer | Uint8Array | string): unknown;
}

export class ExtensionSession {
  extension: ExtensionAPI;
  context: ExtensionContext;
  closed: boolean;
  failError: Error | null;
  done: Promise<void>;
  constructor(extension: ExtensionAPI, options?: { input?: ReadableLike; output?: WritableLike; callbackTimeoutMs?: number; maxFramePayload?: number });
  start(): this;
  stop(): void;
  writeFrame(frame: Buffer): boolean;
  writeMessage(message: unknown): boolean;
  notify(topic: string, payload: unknown): boolean;
  stream(id: number, seq: number, payload?: unknown, final?: boolean, error?: string): boolean;
  callback(capability: string, operation: string, payload?: unknown): Promise<{ ok: boolean; payload: string; error: string; id: number; version: number }>;
}

export function createExtensionServer(
  api: ExtensionAPI | ExtensionSpec | ((api: ExtensionAPI) => void),
  options?: { input?: ReadableLike; output?: WritableLike; callbackTimeoutMs?: number; maxFramePayload?: number },
): ExtensionSession;

export function serveExtension(
  api: ExtensionAPI | ExtensionSpec | ((api: ExtensionAPI) => void),
  options?: { input?: ReadableLike; output?: WritableLike; callbackTimeoutMs?: number; maxFramePayload?: number },
): ExtensionSession;

declare const sdk: {
  API_VERSION: typeof API_VERSION;
  PROTOCOL_V2: typeof PROTOCOL_V2;
  PROTOCOL_V3: typeof PROTOCOL_V3;
  FRAME_MAGIC: typeof FRAME_MAGIC;
  FRAME_VERSION: typeof FRAME_VERSION;
  FRAME_HEADER_BYTES: typeof FRAME_HEADER_BYTES;
  MAX_FRAME_PAYLOAD: typeof MAX_FRAME_PAYLOAD;
  MAX_MESSAGE_BYTES: typeof MAX_MESSAGE_BYTES;
  MAX_CONTROL_BYTES: typeof MAX_CONTROL_BYTES;
  ACTION_OPERATIONS: typeof ACTION_OPERATIONS;
  REGISTRY_KINDS: typeof REGISTRY_KINDS;
  FrameError: typeof FrameError;
  FrameDecoder: typeof FrameDecoder;
  ExtensionSession: typeof ExtensionSession;
  crc32c: typeof crc32c;
  encodeFrame: typeof encodeFrame;
  decodeFrame: typeof decodeFrame;
  defineExtension: typeof defineExtension;
  createExtensionState: typeof createExtensionState;
  createExtensionServer: typeof createExtensionServer;
  serveExtension: typeof serveExtension;
  normalizeEventName: typeof normalizeEventName;
};

export default sdk;
