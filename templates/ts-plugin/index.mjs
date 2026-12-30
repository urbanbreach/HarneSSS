#!/usr/bin/env node
// Starter HarneSSS extension built with the dependency-free TypeScript/Node SDK.
// When copied outside this repository, point the import at `@harness/extension-sdk`
// or the installed `sdk/typescript/index.js` path.
import { defineExtension, defineTool, serveExtension } from "../../sdk/typescript/index.js";

const extension = defineExtension({
  extensionId: "ts-plugin-template",
  capabilities: ["tools", "commands", "hooks"],
  hooks: {
    input: (payload) => {
      if (payload && payload.text === "deny") {
        return { action: "deny", reason: "denied by ts-plugin-template" };
      }
      return { action: "allow" };
    },
  },
  tools: [
    defineTool({
      name: "echo_text",
      description: "Echo text from the TypeScript template plugin",
      parameters: {
        type: "object",
        properties: { text: { type: "string", minLength: 1 } },
        required: ["text"],
        additionalProperties: false,
      },
      label: "Echo text",
      annotations: { readOnlyHint: true },
      async execute(toolCallId, params, signal, onUpdate, ctx) {
        const context = await ctx.getContext();
        await onUpdate({ text: `template:${params.text}` });
        return {
          content: [{ type: "text", text: `template:${params.text}@${context.extension ?? "ts-plugin-template"}` }],
          details: { toolCallId },
          isError: false,
        };
      },
    }),
  ],
  commands: [
    {
      name: "echo",
      description: "Echo arguments as a prompt",
      argument_hint: "[text]",
      handler: (args) => ({ action: "prompt", text: `template prompt: ${args}` }),
    },
  ],
});

serveExtension(extension);
