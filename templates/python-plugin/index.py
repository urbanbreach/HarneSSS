#!/usr/bin/env python3
# Starter HarneSSS extension built with the dependency-free Python SDK.
# When copied outside this repository, replace the SDK path below with the
# absolute path to sdk/python (the host copies the entry into its immutable
# extension directory, so relative paths into the checkout stop resolving).
import sys
from pathlib import Path

for candidate in (
    Path(__file__).resolve().parent / "sdk" / "python",
    Path(__file__).resolve().parents[2] / "sdk" / "python",
):
    if candidate.is_dir():
        sys.path.insert(0, str(candidate))
        break

from harness_ext import define_extension, serve

extension = define_extension({
    "extensionId": "py-plugin-template",
    "capabilities": ["tools", "commands", "hooks"],
    "hooks": {
        "input": lambda payload, ctx, meta=None: (
            {"action": "deny", "reason": "denied by py-plugin-template"}
            if isinstance(payload, dict) and payload.get("text") == "deny"
            else {"action": "allow"}
        ),
    },
    "tools": [
        {
            "name": "echo_text",
            "description": "Echo text from the Python template plugin",
            "parameters": {
                "type": "object",
                "properties": {"text": {"type": "string", "minLength": 1}},
                "required": ["text"],
                "additionalProperties": False,
            },
            "execute": lambda args, ctx, meta=None: {
                "content": [{
                    "type": "text",
                    "text": "template:" + args["text"] + "@" + (
                        ctx.get_context().get("extension") or "py-plugin-template"
                    ),
                }],
                "isError": False,
            },
        },
    ],
    "commands": [
        {
            "name": "echo",
            "description": "Echo arguments as a prompt",
            "argument_hint": "[text]",
            "handler": lambda args, ctx, meta=None: {
                "action": "prompt",
                "text": "template prompt: " + args,
            },
        },
    ],
})

serve(extension)
