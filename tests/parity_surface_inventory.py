#!/usr/bin/env python3
"""Executable parity-surface inventory checks against pinned reference metadata.

This is intentionally narrower than a feature implementation test: it pins the
reference catalog identity/type counts and checks that the documented CLI,
slash-command, RPC, extension-hook, keybinding, and settings surfaces are
mapped in the current tree so closure claims cannot drift silently.
"""
from __future__ import annotations

import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BIN = Path(sys.argv[1] if len(sys.argv) > 1 else str(ROOT / "harness")).resolve()

REFERENCE_MODEL_COUNT = 1980
REFERENCE_MODEL_KEY_SHA256 = "ad33e1e3e7201acfa295342b272fd154c691785552b8b4dc13284e6d0fbe5c01"
REFERENCE_TYPE_COUNTS = {"chat": 1766, "classifier": 122, "image": 92}

REFERENCE_SLASH_COMMANDS = [
    "settings", "model", "thinking", "scoped-models", "login", "logout", "llama",
    "new", "resume", "name", "session", "tree", "fork", "clone", "compact", "import",
    "copy", "export", "share", "bug", "debug", "reload", "hotkeys", "trust", "mcp",
    "changelog", "quit",
]

REFERENCE_RPC_COMMANDS = [
    "abort", "abort_bash", "abort_retry", "bash", "clear_queue", "clone", "compact",
    "cycle_model", "cycle_thinking_level", "export_html", "follow_up", "fork",
    "get_available_models", "get_available_thinking_levels", "get_commands",
    "get_entries", "get_fork_messages", "get_last_assistant_text", "get_messages",
    "get_session_stats", "get_state", "get_tree", "new_session", "prompt",
    "set_auto_compaction", "set_auto_retry", "set_follow_up_mode", "set_model",
    "set_session_name", "set_steering_mode", "set_thinking_level", "steer",
    "switch_session",
]

REFERENCE_EXTENSION_EVENTS = [
    "after_provider_response", "agent_before_settle", "agent_end", "agent_settled",
    "agent_start", "before_agent_start", "before_provider_headers",
    "before_provider_request", "cache_warming_decision", "context",
    "context_with_system", "input", "message_end", "message_start", "message_update",
    "model_request", "model_response", "model_select", "project_trust",
    "resources_discover", "session_before_compact", "session_before_fork",
    "session_before_switch", "session_before_tree", "session_compact", "session_end",
    "session_shutdown", "session_start", "session_switch", "session_tree",
    "thinking_level_select", "tool_call", "tool_execution_end", "tool_execution_start",
    "tool_execution_update", "tool_result", "turn_end", "turn_start", "user_bash",
    "user_shell",
]

REFERENCE_KEYBINDING_IDS = [
    "app.clear", "app.clipboard.pasteImage", "app.editor.external", "app.exit",
    "app.interrupt", "app.message.copy", "app.message.dequeue", "app.message.followUp",
    "app.model.cycleBackward", "app.model.cycleForward", "app.model.select",
    "app.models.clearAll", "app.models.enableAll", "app.models.reorderDown",
    "app.models.reorderUp", "app.models.save", "app.models.toggleProvider",
    "app.session.delete", "app.session.deleteNoninvasive", "app.session.fork",
    "app.session.new", "app.session.rename", "app.session.resume", "app.session.tree",
    "app.session.toggleNamedFilter", "app.session.togglePath", "app.session.toggleSort",
    "app.suspend", "app.thinking.cycle", "app.thinking.save", "app.thinking.toggle",
    "app.tools.expand", "app.tree.editLabel", "app.tree.filter.all",
    "app.tree.filter.cycleBackward", "app.tree.filter.cycleForward",
    "app.tree.filter.default", "app.tree.filter.labeledOnly", "app.tree.filter.noTools",
    "app.tree.filter.userOnly", "app.tree.foldOrUp", "app.tree.toggleLabelTimestamp",
    "app.tree.unfoldOrDown", "tui.altScreen.bottom", "tui.altScreen.halfPageDown",
    "tui.altScreen.halfPageUp", "tui.altScreen.lineDown", "tui.altScreen.lineUp",
    "tui.altScreen.nextPrompt", "tui.altScreen.pageDown", "tui.altScreen.pageUp",
    "tui.altScreen.previousPrompt", "tui.altScreen.search", "tui.altScreen.searchClose",
    "tui.altScreen.searchNext", "tui.altScreen.searchPrevious", "tui.altScreen.top",
    "tui.editor.cursorDown", "tui.editor.cursorLeft", "tui.editor.cursorLineEnd",
    "tui.editor.cursorLineStart", "tui.editor.cursorRight", "tui.editor.cursorUp",
    "tui.editor.cursorWordLeft", "tui.editor.cursorWordRight",
    "tui.editor.deleteCharBackward", "tui.editor.deleteCharForward",
    "tui.editor.deleteToLineEnd", "tui.editor.deleteToLineStart",
    "tui.editor.deleteWordBackward", "tui.editor.deleteWordForward",
    "tui.editor.historyNext", "tui.editor.historyPrevious", "tui.editor.jumpBackward",
    "tui.editor.jumpForward", "tui.editor.pageDown", "tui.editor.pageUp",
    "tui.editor.undo", "tui.editor.yank", "tui.editor.yankPop", "tui.input.copy",
    "tui.input.newLine", "tui.input.submit", "tui.input.tab", "tui.select.cancel",
    "tui.select.confirm", "tui.select.down", "tui.select.pageDown", "tui.select.pageUp",
    "tui.select.up",
]

REFERENCE_SETTINGS_BEHAVIOR_KEYS = [
    "defaultProvider", "defaultModel", "defaultThinkingLevel", "defaultTools",
    "enabledModels", "hideThinkingBlock", "quietStartup", "outputPad",
    "editorPaddingX", "autocompleteMaxVisible", "fullscreenScrollbar", "steeringMode",
    "followUpMode", "shellPath", "shellCommandPrefix", "tuiMode", "theme",
    "sessionShareDestination",
]

REFERENCE_CLI_FLAGS = [
    "--agent-dir", "--append-system-prompt", "--continue", "--exclude-tools",
    "--extension", "--extensions", "--fork", "--list-models", "--mode", "--model",
    "--models", "--no-builtin-tools", "--no-context-files", "--no-extensions",
    "--no-mcp", "--no-prompt-templates", "--no-session", "--no-skills",
    "--no-themes", "--no-tools", "--offline", "--print", "--provider", "--resume",
    "--session", "--session-dir", "--session-id", "--skill", "--prompt-template", "--system-prompt",
    "--theme", "--thinking", "--tools", "--tui-mode", "--use-theme", "--verbose",
]


def check(name: str, condition: bool, detail: object = None) -> None:
    if condition:
        print(f"ok: {name}")
        return
    raise AssertionError(f"{name}: {detail!r}")


def source(path: str) -> str:
    return (ROOT / path).read_text()


def main() -> int:
    raw = subprocess.run([str(BIN), "models", "--json"], capture_output=True, text=True, timeout=30)
    check("models command succeeds", raw.returncode == 0, (raw.returncode, raw.stderr[:200]))
    models = json.loads(raw.stdout)
    base = [m for m in models if m.get("provider") != "stencil"]
    check("reference model catalog count matches", len(base) == REFERENCE_MODEL_COUNT, len(base))
    keys = sorted(f"{m['provider']}:{m['id']}" for m in base)
    key_hash = hashlib.sha256(("\n".join(keys)).encode()).hexdigest()
    check("reference model provider/id identity hash matches", key_hash == REFERENCE_MODEL_KEY_SHA256, key_hash)
    type_counts = {kind: sum(1 for m in base if m.get("type", "chat") == kind) for kind in REFERENCE_TYPE_COUNTS}
    check("reference classifier/image/chat counts match", type_counts == REFERENCE_TYPE_COUNTS, type_counts)

    providers_raw = subprocess.run([str(BIN), "providers", "--json"], capture_output=True, text=True, timeout=30)
    providers = json.loads(providers_raw.stdout)
    provider_ids = {row["id"] for row in providers}
    required_providers = {"openai", "anthropic", "google-ai-ultra",
                          "github-copilot", "kimi-coding", "meta", "xai"}
    check("bundled catalog covers every reference provider plus local/subscription profiles",
          len(providers) >= 44 and required_providers <= provider_ids,
          len(providers))

    app_main = source("app/main.blood")
    cli_common = source("app/cli_common.blood")
    tui_run = source("app/ui/run.blood")
    cli_help = app_main + source("app/ask.blood") + source("app/rpc.blood") + source("app/acp.blood")
    missing_cli = [flag for flag in REFERENCE_CLI_FLAGS if flag not in cli_common and flag not in cli_help and flag not in source("app/ui/run.blood")]
    check("reference CLI flags are wired", not missing_cli, missing_cli)

    missing_slash = [name for name in REFERENCE_SLASH_COMMANDS if f'"{name}"' not in tui_run]
    check("reference slash commands are wired", not missing_slash, missing_slash)

    rpc_source = source("app/rpc.blood")
    missing_rpc = [name for name in REFERENCE_RPC_COMMANDS if f'"{name}"' not in rpc_source]
    check("reference RPC commands are implemented", not missing_rpc, missing_rpc)

    hooks_source = source("extension/hooks.blood")
    missing_events = [name for name in REFERENCE_EXTENSION_EVENTS if f'"{name}"' not in hooks_source]
    check("reference extension events are declared", not missing_events, missing_events)

    keybidings = source("app/ui/keybindings.blood")
    missing_keys = [name for name in REFERENCE_KEYBINDING_IDS if name not in keybidings]
    check("reference keybinding action ids are recognized", not missing_keys, missing_keys)

    settings_source = source("app/settings_compat.blood")
    missing_settings = [key for key in REFERENCE_SETTINGS_BEHAVIOR_KEYS if key not in settings_source]
    check("reference settings behavior keys are parsed", not missing_settings, missing_settings)

    host_source = source("app/extension_host.blood")
    for op in ["context", "getSessionState", "getModel", "listTools", "getCwd"]:
        check(f"extension host callback operation {op} is present", f'"{op}"' in host_source)
    for method in ["select", "confirm", "input", "editor", "notify", "setStatus", "setWidget", "setTitle", "set_editor_text"]:
        check(f"RPC extension UI method {method} is present", f'"{method}"' in rpc_source or f'"{method}"' in source("app/ui/run.blood"))

    print("ok: parity surface inventory checks")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
