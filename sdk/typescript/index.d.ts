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

export interface ThemeColors {
  [token: string]: string | number | undefined;
}

export interface Theme {
  name: string;
  appearance: "dark" | "light" | string;
  colors: ThemeColors;
  fg(color: string, text?: string): string;
  bg(color: string, text?: string): string;
  bold(text?: string): string;
  dim(text?: string): string;
  italic(text?: string): string;
  underline(text?: string): string;
  strikethrough(text?: string): string;
  reverse(text?: string): string;
  style(styles: string | string[] | Record<string, unknown>, text?: string): string;
  reset: string;
}

export type UiDocument = Record<string, unknown> | string;

export interface DialogOptions {
  timeout?: number;
  timeout_ms?: number;
  signal?: AbortSignalLike;
  blockedKind?: string;
  blocked_kind?: string;
}

export interface AbortSignalLike {
  readonly aborted: boolean;
  readonly reason?: unknown;
  onabort?: ((event: unknown) => void) | null;
  addEventListener(type: string, listener: ((event: unknown) => void) | { handleEvent(event: unknown): void }, options?: unknown): void;
  removeEventListener(type: string, listener: unknown): void;
  throwIfAborted?(): void;
}

export interface AutocompleteResult {
  prefix?: string;
  items: unknown[];
  completions?: unknown[];
}

export interface AutocompleteProvider {
  id?: string;
  getSuggestions?(lines: string[], line: number, col: number, ctx?: ExtensionContext): unknown;
  autocomplete?(lines: string[], line: number, col: number, ctx?: ExtensionContext): unknown;
  getCompletions?(lines: string[], line: number, col: number, ctx?: ExtensionContext): unknown;
  complete?(lines: string[], line: number, col: number, ctx?: ExtensionContext): unknown;
  applyCompletion?(lines: string[], line: number, col: number, item: unknown, prefix: string, ctx?: ExtensionContext): unknown;
  shouldTriggerFileCompletion?(lines: string[], line: number, col: number, ctx?: ExtensionContext): unknown;
  [key: string]: unknown;
}

export interface CustomUiResult {
  action?: string;
  value?: unknown;
  focus?: unknown;
  cancelled?: boolean;
  [key: string]: unknown;
}

export interface InteractiveCustomEvent {
  kind: string;
  key?: string;
  mods?: number;
  mouse?: boolean;
  x?: number;
  y?: number;
  focus?: string;
  document?: UiDocument;
  result?: CustomUiResult;
  [key: string]: unknown;
}

export interface InteractiveCustomComponent {
  document?: UiDocument;
  handleInput?(key: string, event: InteractiveCustomEvent): unknown | Promise<unknown>;
  render?(width: number): UiDocument | { document?: UiDocument; focus?: string } | Promise<UiDocument | { document?: UiDocument; focus?: string }>;
  update?(event: InteractiveCustomEvent): unknown | Promise<unknown>;
  invalidate?(): unknown | Promise<unknown>;
  requestRender?(): unknown;
  close?(result?: CustomUiResult | string | boolean): unknown;
  [key: string]: unknown;
}

export interface InteractiveCustomOptions {
  interactive?: boolean;
  poll_ms?: number;
  pollMs?: number;
}

export interface UiContext {
  select(title: string, options?: string[] | DialogOptions, dialogOptions?: DialogOptions): Promise<unknown>;
  confirm(title: string, message?: string | DialogOptions, dialogOptions?: DialogOptions): Promise<unknown>;
  input(title: string, placeholder?: string | DialogOptions, dialogOptions?: DialogOptions): Promise<unknown>;
  editor(title: string, prefill?: string | DialogOptions, dialogOptions?: DialogOptions): Promise<unknown>;
  getEditorText(): Promise<string>;
  getToolsExpanded(): Promise<boolean>;
  setToolsExpanded(expanded: boolean): Promise<unknown>;
  setWorkingMessage(text: string): Promise<unknown>;
  setWorkingVisible(visible: boolean): Promise<unknown>;
  setWorkingIndicator(frames: string[] | { frames?: string[]; interval_ms?: number; intervalMs?: number }, intervalMs?: number): Promise<unknown>;
  setHiddenThinkingLabel(text: string): Promise<unknown>;
  getAllThemes(): Promise<Theme[]>;
  getTheme(name?: string): Promise<Theme>;
  setTheme(name: string): Promise<{ success?: boolean; error?: string; [key: string]: unknown }>;
  getEditorComponent(): Promise<UiDocument | null>;
  setEditorComponent(component?: UiDocument | ((ctx: ExtensionContext) => UiDocument | Promise<UiDocument>) | null): Promise<unknown>;
  addAutocompleteProvider(provider: AutocompleteProvider | ((...args: unknown[]) => unknown), options?: { id?: string }): Promise<unknown>;
  custom(
    factoryOrOptions:
      | UiDocument
      | ((ctx: ExtensionContext, options?: Record<string, unknown>) => UiDocument | { document?: UiDocument; overlay?: unknown; overlay_options?: Record<string, unknown> } | Promise<unknown>)
      | ((event: InteractiveCustomEvent, ctx: ExtensionContext, options?: Record<string, unknown>) => UiDocument | InteractiveCustomComponent | { document?: UiDocument; overlay?: unknown; overlay_options?: Record<string, unknown>; focus?: string } | Promise<unknown>)
      | { document?: UiDocument; factory?: (event: InteractiveCustomEvent, ctx: ExtensionContext, options?: Record<string, unknown>) => unknown; overlay?: unknown; overlay_options?: Record<string, unknown>; timeout_ms?: number; timeout?: number; interactive?: boolean },
    options?: DialogOptions & InteractiveCustomOptions & { overlay?: unknown; overlay_options?: Record<string, unknown>; overlayOptions?: Record<string, unknown> },
  ): Promise<CustomUiResult>;
  updateRenderer(
    target: "tool" | "message" | "entry" | "markdown" | "component",
    name: string,
    documentOrFn: UiDocument | ((ctx: ExtensionContext) => UiDocument | Promise<UiDocument>),
  ): Promise<unknown>;
  onTerminalInput(handler: (data: string, ctx: ExtensionContext, payload?: Record<string, unknown>) => unknown): () => void;
  notify(message: string, type?: string): boolean;
  setStatus(key: string, text: string): boolean;
  setWidget(key: string, lines: string[] | string | UiDocument): boolean;
  setHeader(lines: string[] | string | UiDocument): boolean;
  setFooter(lines: string[] | string | UiDocument): boolean;
  document(documentOrFn: UiDocument | (() => UiDocument)): boolean;
  setTitle(title: string): boolean;
  setEditorText(text: string): boolean;
  pasteToEditor(text: string): boolean;
  component(documentOrFn: UiDocument | ((ctx: ExtensionContext) => UiDocument | Promise<UiDocument>)): unknown;
  canvas(rows: string[] | string, options?: Record<string, unknown>): Record<string, unknown>;
}

export interface QueuedActionResponse {
  status: string;
  id?: number;
  result?: unknown;
  error?: string;
  [key: string]: unknown;
}

export interface ActionContext {
  (operation: string, payload?: Record<string, unknown>, waitMs?: number): Promise<QueuedActionResponse>;
  invoke(operation: string, payload?: Record<string, unknown>, waitMs?: number): Promise<QueuedActionResponse>;
  wait(operation: string, payload?: Record<string, unknown>, waitMs?: number): Promise<QueuedActionResponse>;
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
    message(payload?: Record<string, unknown>): Promise<QueuedActionResponse>;
    setName(payload?: Record<string, unknown>): Promise<QueuedActionResponse>;
    setModel(payload?: Record<string, unknown>): Promise<QueuedActionResponse>;
    setThinking(payload?: Record<string, unknown>): Promise<QueuedActionResponse>;
    shutdown(payload?: Record<string, unknown>): Promise<QueuedActionResponse>;
    waitForIdle(payload?: Record<string, unknown>): Promise<QueuedActionResponse>;
    getContextUsage(payload?: Record<string, unknown>): Promise<QueuedActionResponse>;
    getSystemPrompt(payload?: Record<string, unknown>): Promise<QueuedActionResponse>;
    getSystemPromptOptions(payload?: Record<string, unknown>): Promise<QueuedActionResponse>;
    getMcpServers(payload?: Record<string, unknown>): Promise<QueuedActionResponse>;
    getCommands(payload?: Record<string, unknown>): Promise<QueuedActionResponse>;
    getSettings(payload?: Record<string, unknown>): Promise<QueuedActionResponse>;
  };
  model: { set(payload?: Record<string, unknown>): Promise<QueuedActionResponse> };
  thinking: { set(payload?: Record<string, unknown>): Promise<QueuedActionResponse> };
  tools: {
    setActive(payload?: Record<string, unknown>): Promise<QueuedActionResponse>;
    execute(payload?: Record<string, unknown>): Promise<QueuedActionResponse>;
    getActive(payload?: Record<string, unknown>): Promise<QueuedActionResponse>;
    getAll(payload?: Record<string, unknown>): Promise<QueuedActionResponse>;
  };
  process: { exec(payload?: Record<string, unknown>): Promise<QueuedActionResponse> };
  settings: { get(): Promise<Record<string, unknown>> };
  getSettings(): Promise<Record<string, unknown>>;
}

export interface SessionEntry {
  id: string;
  parentId?: string;
  parent?: string;
  role?: string;
  content?: string;
  labels?: string[];
  [key: string]: unknown;
}

export interface SessionManager {
  getCwd(): Promise<string>;
  getSessionDir(): Promise<string>;
  getSessionId(): Promise<string>;
  getSessionFile(): Promise<string>;
  getSessionName(): Promise<string>;
  getHeader(): Promise<Record<string, unknown> | null>;
  getEntries(): Promise<SessionEntry[]>;
  getEntry(id: string): Promise<SessionEntry | null>;
  getBranch(leaf?: string): Promise<SessionEntry[]>;
  getTree(): Promise<Record<string, unknown>>;
  getLeafId(): Promise<string>;
  getLeafEntry(): Promise<SessionEntry | null>;
  getLabel(target?: string): Promise<unknown[]>;
  buildContextEntries(): Promise<SessionEntry[]>;
  buildSessionProjection(): Promise<Record<string, unknown>>;
  getSessionState(): Promise<Record<string, unknown>>;
}

export interface ModelRegistry {
  getModel(): Promise<Record<string, unknown>>;
  getProvider(): Promise<Record<string, unknown>>;
  getThinkingLevel(): Promise<string>;
  getScopedModels(): Promise<unknown[]>;
  getProviderAuth(provider?: string): Promise<Record<string, unknown>>;
  streamSimple(...args: unknown[]): Promise<unknown>;
  stream(...args: unknown[]): Promise<unknown>;
  complete(...args: unknown[]): Promise<unknown>;
}

export interface ToolResult {
  content: Array<Record<string, unknown>>;
  isError: boolean;
  structuredContent?: unknown;
  details?: unknown;
  usage?: unknown;
  terminate?: boolean;
  nestedCalls?: number;
}

export interface ToolListContext {
  (): Promise<unknown[]>;
  list(): Promise<unknown[]>;
  getTools(): Promise<unknown[]>;
  getAll(): Promise<unknown[]>;
  getActive(): Promise<unknown[]>;
  getActiveTools(): Promise<unknown[]>;
  execute(name: string, args?: Record<string, unknown>, options?: ToolExecuteOptions): Promise<ToolResult>;
  setActive(active: string[] | Record<string, unknown>, inactive?: string[] | Record<string, unknown>, options?: Record<string, unknown>): Promise<QueuedActionResponse>;
}

export interface ToolExecuteOptions {
  signal?: AbortSignalLike;
  onUpdate?: (update: unknown, payload?: Record<string, unknown>) => unknown;
  parent_call_id?: string;
  parentCallId?: string;
  timeout_ms?: number;
  timeoutMs?: number;
}

export interface ExecOptions {
  signal?: AbortSignalLike;
  timeout?: number;
  timeout_ms?: number;
  cwd?: string;
  maxBuffer?: number;
  max_buffer?: number;
}

export interface ExecResult {
  stdout: string;
  stderr: string;
  code: number;
  killed: boolean;
  truncated: boolean;
}

export interface HostContext {
  cwd: string;
  workspace: string;
  sessionName?: string;
  sessionFile?: string;
  sessionDir?: string;
  sessionId?: string;
  provider?: string;
  model?: string;
  thinking?: string;
  hasUI?: boolean;
  tools?: string[];
  extension?: string;
  extensionId?: string;
  permission_mode?: string;
  project_trusted?: boolean;
  mode?: string;
  isIdle?: boolean;
  hasPendingMessages?: boolean;
  contextUsageJson?: string;
  systemPrompt?: string;
  systemPromptOptionsJson?: string;
  scopedModelsJson?: string;
  [key: string]: unknown;
}

export interface ExtensionContext {
  cwd: string;
  workspace: string;
  extensionId: string;
  permissionMode: string;
  projectTrusted: boolean;
  mode: string;
  hasUI: boolean;
  provider: string;
  model: string;
  thinkingLevel: string;
  scopedModels: unknown[];
  signal: AbortSignalLike;
  getContext(): Promise<HostContext>;
  isProjectTrusted(): Promise<boolean>;
  ui: UiContext;
  action: ActionContext;
  sessionManager: SessionManager;
  modelRegistry: ModelRegistry;
  tools: ToolListContext;
  executeTool(name: string, args?: Record<string, unknown>, options?: ToolExecuteOptions): Promise<ToolResult>;
  events: {
    on(topic: string, handler: (data: unknown, ctx: ExtensionContext, meta?: Record<string, unknown>) => unknown): unknown;
    emit(topic: string, data?: unknown): Promise<boolean>;
  };
  getFlag(name: string): Promise<unknown>;
  getAllFlags(): Promise<Record<string, unknown>>;
  registerFlag(name: string, definition: Record<string, unknown>): Promise<Record<string, unknown>>;
  getPendingNamespaces(): Record<string, unknown>;
  registerPendingNamespace(namespace: string | Record<string, unknown>, ready: unknown, options?: Record<string, unknown>): Promise<Record<string, unknown>>;
  isIdle(): Promise<boolean>;
  abort(options?: Record<string, unknown>): Promise<QueuedActionResponse>;
  hasPendingMessages(): Promise<boolean>;
  shutdown(options?: string | Record<string, unknown>): Promise<QueuedActionResponse>;
  getContextUsage(): Promise<Record<string, unknown>>;
  compact(options?: string | Record<string, unknown>): Promise<QueuedActionResponse>;
  getSystemPrompt(): Promise<string>;
  getSystemPromptOptions(): Promise<Record<string, unknown>>;
  waitForIdle(options?: number | Record<string, unknown>): Promise<Record<string, unknown>>;
  newSession(options?: string | Record<string, unknown>): Promise<QueuedActionResponse>;
  fork(entryId: string | Record<string, unknown>, options?: Record<string, unknown>): Promise<QueuedActionResponse>;
  navigateTree(targetId: string | Record<string, unknown>, options?: Record<string, unknown>): Promise<QueuedActionResponse>;
  switchSession(sessionPath: string | Record<string, unknown>, options?: Record<string, unknown>): Promise<QueuedActionResponse>;
  reload(options?: Record<string, unknown>): Promise<QueuedActionResponse>;
  getSettings(): Promise<Record<string, unknown>>;
  getMcpServers(): Promise<unknown[]>;
  sendMessage(message: unknown, options?: Record<string, unknown>): Promise<QueuedActionResponse>;
  sendUserMessage(content: unknown, options?: Record<string, unknown>): Promise<QueuedActionResponse>;
  appendEntry(customType: string | Record<string, unknown>, data?: unknown): Promise<QueuedActionResponse>;
  appendUsage(record?: Record<string, unknown>): Promise<QueuedActionResponse>;
  setSessionName(name: string, options?: Record<string, unknown>): Promise<QueuedActionResponse>;
  getSessionName(): Promise<string>;
  setLabel(entryId: string | Record<string, unknown>, label?: string, options?: Record<string, unknown>): Promise<QueuedActionResponse>;
  exec(command: string | string[], args?: string[] | ExecOptions, options?: ExecOptions): Promise<ExecResult>;
  setModel(model: string | Record<string, unknown>, options?: Record<string, unknown>): Promise<boolean>;
  getThinkingLevel(): Promise<string>;
  setThinkingLevel(level: string, options?: Record<string, unknown>): Promise<boolean>;
  getActiveTools(): Promise<unknown[]>;
  getAllTools(): Promise<unknown[]>;
  setActiveTools(active: string[] | Record<string, unknown>, inactive?: string[] | Record<string, unknown>, options?: Record<string, unknown>): Promise<QueuedActionResponse>;
  getCommands(): CommandDescriptor[];
  registerToolRenderer(resolver: ToolRendererResolver): ExtensionAPI;
  registerVirtualModel(definition: VirtualModelDefinition | string, maybeDefinition?: VirtualModelDefinition): ExtensionAPI;
  unregisterVirtualModel(definition: VirtualModelDefinition | string, maybeId?: string): boolean;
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
  registerMessageRenderer(customType: string, renderer: unknown): Promise<Record<string, unknown>>;
  registerEntryRenderer(customType: string, renderer: unknown): Promise<Record<string, unknown>>;
  registerComponent(name: string, renderer: unknown): Promise<Record<string, unknown>>;
  registerMarkdownTransformer(transformer: unknown, options?: Record<string, unknown>): Promise<Record<string, unknown>>;
}

export type HookHandler = (
  payload: unknown,
  ctx: ExtensionContext,
  meta?: Record<string, unknown>,
) => unknown | Promise<unknown>;

export type ToolExecuteHandler =
  | ((toolCallId: string, params: Record<string, unknown>, signal: AbortSignalLike, onUpdate: (update: unknown) => unknown, ctx: ExtensionContext) => unknown | Promise<unknown>)
  | ((args: Record<string, unknown>, ctx: ExtensionContext, meta?: Record<string, unknown>) => unknown | Promise<unknown>);

export interface ToolDefinition {
  name: string;
  description?: string;
  parameters?: Record<string, unknown>;
  inputSchema?: Record<string, unknown>;
  schema?: Record<string, unknown>;
  idempotent?: boolean;
  annotations?: {
    readOnlyHint?: boolean;
    destructiveHint?: boolean;
    idempotentHint?: boolean;
    openWorldHint?: boolean;
  };
  namespace?: string | { name?: string; aliases?: string[]; description?: string; instructions?: string };
  label?: string;
  promptSnippet?: string;
  prompt_snippet?: string;
  promptGuidelines?: string[];
  prompt_guidelines?: string[];
  exposure?: string;
  outputSchema?: Record<string, unknown>;
  output_schema?: Record<string, unknown>;
  executionMode?: string;
  execution_mode?: string;
  defaultActive?: boolean;
  default_active?: boolean;
  reachesTools?: "all" | string[] | ((input: unknown, ctx: ExtensionContext, meta?: Record<string, unknown>) => unknown);
  reaches_tools?: "all" | string[];
  constrainedSampling?: Record<string, unknown>;
  constrained_sampling?: Record<string, unknown>;
  prepareArguments?: (args: Record<string, unknown>, ctx: ExtensionContext, meta?: Record<string, unknown>) => unknown;
  prepare_arguments?: (args: Record<string, unknown>, ctx: ExtensionContext, meta?: Record<string, unknown>) => unknown;
  prepareLoadout?: (loadout: unknown, ctx: ExtensionContext, meta?: Record<string, unknown>) => unknown;
  prepare_loadout?: (loadout: unknown, ctx: ExtensionContext, meta?: Record<string, unknown>) => unknown;
  directCallError?: (...args: unknown[]) => unknown;
  direct_call_error?: (...args: unknown[]) => unknown;
  execute?: ToolExecuteHandler;
  executeSignature?: string;
  signature?: string;
  handler?: ToolExecuteHandler;
  run?: ToolExecuteHandler;
  call?: ToolExecuteHandler;
}

export interface CommandDescriptor {
  name: string;
  description: string;
  argument_hint: string;
  completions: string[];
}

export interface CommandDefinition {
  name?: string;
  description?: string;
  argumentHint?: string;
  argument_hint?: string;
  completions?: string[];
  getArgumentCompletions?: (argumentsText: string, ctx?: ExtensionContext, payload?: Record<string, unknown>) => unknown | Promise<unknown>;
  get_argument_completions?: (argumentsText: string, ctx?: ExtensionContext, payload?: Record<string, unknown>) => unknown | Promise<unknown>;
  handler?: (args: string, ctx: ExtensionContext, meta?: Record<string, unknown>) => unknown | Promise<unknown>;
  execute?: (args: string, ctx: ExtensionContext, meta?: Record<string, unknown>) => unknown | Promise<unknown>;
  run?: (args: string, ctx: ExtensionContext, meta?: Record<string, unknown>) => unknown | Promise<unknown>;
}

export interface ProviderDefinition {
  id?: string;
  name?: string;
  baseUrl?: string;
  api?: string;
  apiKey?: string | ((ctx: ExtensionContext, provider?: ProviderDefinition) => unknown | Promise<unknown>);
  api_key?: string | ((ctx: ExtensionContext, provider?: ProviderDefinition) => unknown | Promise<unknown>);
  headers?: Record<string, unknown> | ((ctx: ExtensionContext, provider?: ProviderDefinition) => unknown | Promise<unknown>);
  authHeader?: boolean | string;
  auth_header?: boolean | string;
  models?: Array<Record<string, unknown>>;
  refreshModels?: (context: Record<string, unknown>, ctx?: ExtensionContext) => unknown | Promise<unknown>;
  refresh_models?: (context: Record<string, unknown>, ctx?: ExtensionContext) => unknown | Promise<unknown>;
  oauth?: { login?: (...args: unknown[]) => unknown | Promise<unknown>; [key: string]: unknown } | ((...args: unknown[]) => unknown | Promise<unknown>);
  login?: (...args: unknown[]) => unknown | Promise<unknown>;
  streamSimple?: (...args: unknown[]) => unknown | Promise<unknown>;
  stream_simple?: (...args: unknown[]) => unknown | Promise<unknown>;
  stream?: (...args: unknown[]) => unknown | Promise<unknown>;
  complete?: (...args: unknown[]) => unknown | Promise<unknown>;
  [key: string]: unknown;
}

export interface VirtualModelDefinition {
  id?: string;
  model?: string;
  name?: string;
  provider?: string;
  providerId?: string;
  type?: string;
  contextWindow?: number;
  maxTokens?: number;
  [key: string]: unknown;
}

export interface McpServerDefinition {
  name: string;
  transport?: string;
  command?: string;
  args?: string[];
  env?: Record<string, string>;
  url?: string;
  headers?: Record<string, string>;
  enabled?: boolean;
  timeout_ms?: number;
  protocol_version?: string;
  exposure?: string;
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

export type ToolRendererResolver = (
  toolName: string,
  next: (toolName?: string) => unknown,
) => unknown;

export type ExtensionUnsubscribe = (() => void) & ExtensionAPI;

export interface ExtensionAPI {
  readonly __harnessExtension: true;
  extensionId: string;
  capabilities: string[];
  tools: Map<string, ToolDefinition>;
  commands: Map<string, CommandDefinition>;
  commandList: CommandDefinition[];
  providers: Map<string, ProviderDefinition>;
  mcpServers: McpServerDefinition[];
  renderers: RendererDefinition[];
  toolRenderers: ToolRendererResolver[];
  shortcuts: Record<string, unknown>[];
  virtualModels: Map<string, VirtualModelDefinition>;
  autocompleteProviders: Array<{ id: string; provider: AutocompleteProvider | ((...args: unknown[]) => unknown) }>;
  terminalInputHandlers: Array<(data: string, ctx: ExtensionContext, payload?: Record<string, unknown>) => unknown>;
  hooks: Map<string, HookHandler[]>;
  tickHandlers: Array<(payload: Record<string, unknown>, ctx: ExtensionContext, meta?: Record<string, unknown>) => unknown | Promise<unknown>>;
  customHandlers: Map<string, (payload: unknown, ctx: ExtensionContext, request?: unknown) => unknown | Promise<unknown>>;
  on(event: string | string[], handler: HookHandler | HookHandler[]): ExtensionUnsubscribe;
  onTick(handler: (payload: Record<string, unknown>, ctx: ExtensionContext, meta?: Record<string, unknown>) => unknown | Promise<unknown>): ExtensionAPI;
  handle(route: string, handler: (payload: unknown, ctx: ExtensionContext, request?: unknown) => unknown | Promise<unknown>): ExtensionAPI;
  registerTool(definition: ToolDefinition): ExtensionAPI;
  registerTool(name: string, handler: ToolDefinition["execute"] | Omit<ToolDefinition, "name">): ExtensionAPI;
  registerCommand(definition: CommandDefinition): ExtensionAPI;
  registerCommand(name: string, handler: CommandDefinition["handler"] | Omit<CommandDefinition, "name">): ExtensionAPI;
  getCommands(): CommandDescriptor[];
  registerProvider(definition: ProviderDefinition): ExtensionAPI;
  registerProvider(id: string, definition?: ProviderDefinition): ExtensionAPI;
  unregisterProvider(id: string): Promise<boolean>;
  registerVirtualModel(definition: VirtualModelDefinition | string, maybeDefinition?: VirtualModelDefinition): ExtensionAPI;
  unregisterVirtualModel(definition: VirtualModelDefinition | string, maybeId?: string): boolean;
  registerMcpServer(definition: McpServerDefinition): ExtensionAPI;
  unregisterMcpServer(name: string): boolean;
  getMcpServers(): Promise<unknown[]>;
  registerRenderer(definition: RendererDefinition): ExtensionAPI;
  registerToolRenderer(resolver: ToolRendererResolver): ExtensionAPI;
  registerMessageRenderer(customType: string, renderer: unknown): ExtensionAPI;
  registerEntryRenderer(customType: string, renderer: unknown): ExtensionAPI;
  registerComponent(name: string, renderer: unknown): ExtensionAPI;
  registerMarkdownTransformer(transformer: unknown, options?: { name?: string; messageTypes?: string[]; message_types?: string[] } | string): ExtensionAPI;
  registerFlag(name: string, definition: Record<string, unknown>): ExtensionAPI;
  getFlag(name: string): Promise<unknown>;
  getAllFlags(): Promise<Record<string, unknown>>;
  registerShortcut(definition: Record<string, unknown>): ExtensionAPI;
  registerPendingNamespace(namespace: string | Record<string, unknown>, ready: unknown, options?: Record<string, unknown>): Promise<Record<string, unknown>>;
  getPendingNamespaces(): Record<string, unknown>;
  sendMessage(message: unknown, options?: Record<string, unknown>): Promise<QueuedActionResponse>;
  sendUserMessage(content: unknown, options?: Record<string, unknown>): Promise<QueuedActionResponse>;
  appendEntry(customType: string | Record<string, unknown>, data?: unknown): Promise<QueuedActionResponse>;
  appendUsage(record?: Record<string, unknown>): Promise<QueuedActionResponse>;
  setSessionName(name: string, options?: Record<string, unknown>): Promise<QueuedActionResponse>;
  getSessionName(): Promise<string>;
  setLabel(entryId: string | Record<string, unknown>, label?: string, options?: Record<string, unknown>): Promise<QueuedActionResponse>;
  exec(command: string | string[], args?: string[] | ExecOptions, options?: ExecOptions): Promise<ExecResult>;
  getActiveTools(): Promise<unknown[]>;
  getAllTools(): Promise<unknown[]>;
  getTools(): Promise<unknown[]>;
  setActiveTools(active: string[] | Record<string, unknown>, inactive?: string[] | Record<string, unknown>, options?: Record<string, unknown>): Promise<QueuedActionResponse>;
  setModel(model: string | Record<string, unknown>, options?: Record<string, unknown>): Promise<boolean>;
  getThinkingLevel(): Promise<string>;
  setThinkingLevel(level: string, options?: Record<string, unknown>): Promise<boolean>;
  getSettings(): Promise<Record<string, unknown>>;
  reload(options?: Record<string, unknown>): Promise<QueuedActionResponse>;
  events: {
    on(topic: string, handler: (data: unknown, ctx?: ExtensionContext, meta?: Record<string, unknown>) => unknown): unknown;
    emit(topic: string, data?: unknown): Promise<boolean>;
  };
  onEvent: ExtensionAPI["events"]["on"];
  emitEvent: ExtensionAPI["events"]["emit"];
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
  flags?: Array<{ name: string; description?: string; type: "boolean" | "string"; default?: unknown }> | Record<string, Record<string, unknown>>;
  pendingNamespaces?: Array<string | Record<string, unknown>> | Record<string, unknown>;
  virtualModels?: VirtualModelDefinition[];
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
export function defineTool(definition: ToolDefinition): ToolDefinition;
export function defineTool(name: string, handler: ToolDefinition["execute"] | Omit<ToolDefinition, "name">): ToolDefinition;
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
  callback(
    capability: string,
    operation: string,
    payload?: unknown,
    options?: { timeoutMs?: number } | number,
  ): Promise<{ ok: boolean; payload: string; error: string; id: number; version: number }>;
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
  defineTool: typeof defineTool;
  createExtensionState: typeof createExtensionState;
  createExtensionServer: typeof createExtensionServer;
  serveExtension: typeof serveExtension;
  normalizeEventName: typeof normalizeEventName;
};

export default sdk;
