#!/usr/bin/env python3
"""Binary size and raw-marker audit for the optimized launcher and runtime.

Markers are supporting evidence, not a call-graph proof: a literal can satisfy a
required marker, while inlining or stripping can hide a forbidden one. Behavioral
integration tests and enforced size limits are separate gates.
"""
import argparse
import hashlib
import json
from pathlib import Path

# Launcher ceiling re-baselined for the extension-system increment; the heavy
# image codec is isolated in the uncapped harness-bimg helper so core startup
# RSS and size stay bounded.
CORE_LIMIT = 2_883_584
# Ceilings re-baselined for the extension-system increment
# (bench/gates.sh and docs/decisions.md).
ACP_LIMIT = 3_670_016
RUNTIME_LIMIT = 6_815_744
REQUIRED = (
    b"installer/config.json",
    b"--harness-internal-manager-delegate",
    b"HARNESS_MANAGER_DELEGATING=1",
    b"harness-manager output exceeds the delegate limit",
    b"harness.app:harness.app.extension_delegate",
    b"--harness-internal-runtime-delegate",
    b"HARNESS_RUNTIME_DELEGATING",
    # The old runtime_delegate wrapper is inlined into app_main under full LTO;
    # require the shared launcher and option-splitting bodies it now reaches.
    b"harness.app:harness.app.launcher_exec",
    b"harness.app:harness.app.split_runtime_overrides",
    b"harness.app:harness.app.parse_installer_status",
    b"harness.app:harness.app.encode_status",
    # ACP adapter delegation (app/acp_launcher.blood): the launcher carries the
    # delegate flag, the env marker name, and the acp_delegate body, but never
    # the ACP server itself.
    b"--harness-internal-acp-delegate",
    b"HARNESS_ACP_DELEGATING",
    b"harness.app:harness.app.acp_delegate",
)
FORBIDDEN = (
    b"harness.app:harness.app.installer_defaulted_args",
    b"harness.app:harness.app.parse_installer_default",
    b"harness.app:harness.app.installer_default_error",
    b"harness.app:harness.app.default_backend_kind",
    b"harness.app:harness.app.install_extension_bytes",
    b"harness.manager:harness.manager.catalog_main",
    b"harness.manager:harness.manager.decode_config",
    b"harness.manager:harness.manager.doctor_main",
    b"harness.app:harness.app.ui.tui_main",
    b"harness.app:harness.app.ui.draw_view",
    b"harness.manager:harness.manager.content_main",
    b"harness.manager:harness.manager.resolve_content",
    # The launcher must not link the ACP server entry, its dispatch, or the
    # shared agent core. Blood 0.0.28 inlines acp_main, so the ACP-server-only
    # action body marker covers the same entry path.
    b"harness.app:harness.app.acp_apply_action",
    b"harness.acp:harness.acp.main",
    b"harness:harness.agent.agent_next_impl",
)
RUNTIME_REQUIRED = (
    b"harness.app:harness.app.ui.tui_main",
    b"harness.app:harness.app.ui.draw_view",
    b"harness.app:harness.app.decode_content_instructions",
    # A2 resolve_startup_instructions delegates through this shared body.
    b"harness.app:harness.app.resolve_blocks_at_timeout",
    b"harness:harness.agent.outgoing_messages",
    b"harness.app:harness.app.parse_command_at",
    b"harness.app:harness.app.parse_command_args",
    b"harness.app:harness.app.expand_prompt",
    b"harness.app:harness.app.scan_prompt_candidates",
    b"harness.app:harness.app.valid_prompt_id",
    # parse_slash_command and the fetch_prompt wrappers inline under full LTO;
    # expand_new_input_with_options (now called directly with discovery and
    # explicit-resource options) and decode_content_instructions keep the
    # shipped slash/prompt-fetch path covered (behavior is asserted by skills
    # and explicit-resource integration).
    b"harness.app:harness.app.expand_new_input_with_options",
    # Stage 2 wired production row/client APIs: the strict row decoder and
    # the fixed-sibling list and scoped-mutation capture bodies. The shared
    # preparation wrapper prepare_new_input_timeout inlines under thin LTO
    # (like the A2 expand_new_input wrapper before it), so the expansion path
    # stays covered transitively by the parse/expand/fetch markers above
    # rather than by a fragile wrapper symbol.
    b"harness.app:harness.app.decode_content_rows",
    b"harness.app:harness.app.list_content_rows_at_timeout",
    b"harness.app:harness.app.mutate_content_row_at_timeout",
)
RUNTIME_FORBIDDEN = (
    b"harness.app:harness.app.runtime_delegate",
    b"harness.app:harness.app.runtime_delegate_with_theme",
    b"harness.app:harness.app.load_theme",
    b"harness.app:harness.app.tui_delegate",
    b"harness.app:harness.app.theme_env",
    b"harness.app:harness.app.validate_theme",
    b"harness.app:harness.app.load_lock",
    b"harness.app:harness.app.decode_lock",
    b"harness.app:harness.app.validate_manifest",
    b"harness.app:harness.app.acquire_extension_guard",
    b"harness.app:harness.app.extension_sha256",
    b"harness.app:harness.app.install_extension",
    b"harness.app:harness.app.save_lock",
    b"harness.app:harness.app.remove_extension",
    b"harness.app:harness.app.set_extension_enabled",
    b"harness.app:harness.app.capability_status_state",
    b"harness.app:harness.app.discover_rows_text",
    b"harness.manager:harness.manager.content_main",
    b"harness.manager:harness.manager.resolve_content",
    b"harness.manager:harness.manager.resolve_frames",
    b"harness.manager:harness.manager.resolve_runtime_snapshot",
    b"harness.manager:harness.manager.resolve_runtime_prompt",
    b"harness.manager:harness.manager.read_verified_content_body",
    b"harness.manager:harness.manager.collect_selected_targets",
    b"harness.manager:harness.manager.content_row_in_scope",
    b"harness.manager:harness.manager.content_runtime_options",
    b"harness.manager:harness.manager.load_content_lock",
    b"harness.manager:harness.manager.decode_content_lock",
    b"harness.manager:harness.manager.load_content_trust",
    b"harness.manager:harness.manager.acquire_content_guard",
    b"harness.manager:harness.manager.install_content",
    b"harness.manager:harness.manager.mutate_content",
    b"harness.manager:harness.manager.mutate_content_in_scope",
    b"harness.manager:harness.manager.mutate_content_scoped",
    b"harness.manager:harness.manager.list_content_rows",
    b"harness.manager:harness.manager.content_row_text",
    b"harness.manager:harness.manager.append_content_list_row",
    b"harness.manager:harness.manager.sha256_bytes",
    # The runtime must not link the ACP server entry or its dispatch.
    b"harness.app:harness.app.acp_apply_action",
    b"harness.acp:harness.acp.main",
)

# ACP adapter audit (harness-acp, --acp PATH). Two spellings from the placement
# decision cannot be required as raw bytes and are covered transitively instead,
# exactly like the prepare_new_input_timeout wrapper in RUNTIME_REQUIRED above:
# * harness.acp:harness.acp.main — the acp package entry is inlined under thin
#   LTO (harness.runtime:harness.runtime.main is likewise absent from
#   harness-runtime, which is why RUNTIME_REQUIRED never listed it). The usage
#   line only acp_run emits and the marker-gate refusal line keep the entry
#   path covered.
# * --harness-internal-acp-delegate — the string pool splits the flag into
#   "--harness-intern" plus a suffix-merged "al-acp-delegate" (the same split
#   hides --harness-internal-runtime-delegate inside harness-runtime). The
#   refusal line plus HARNESS_ACP_DELEGATING keep the marker-pair gate covered.
# Both absences were verified against the built binary with this file's raw-byte
# method; they are reported to the parent instead of weakening the audit.
ACP_REQUIRED = (
    b"harness.app:harness.app.acp_apply_action",
    b"harness:harness.agent.agent_next_impl",
    b"HARNESS_ACP_DELEGATING",
    b"harness: recursive acp delegate refused",
    b"usage: harness-acp acp [--fake] [--yes]",
)
ACP_FORBIDDEN = (
    b"harness.app:harness.app.ui.tui_main",
    b"harness.app:harness.app.ui.draw_view",
    b"harness.app:harness.app.runtime_delegate",
    b"harness.app:harness.app.ask_main",
)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("binary", type=Path)
    parser.add_argument("--runtime", type=Path)
    parser.add_argument("--acp", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    raw = args.binary.read_bytes()
    missing = [marker.decode() for marker in REQUIRED if marker not in raw]
    linked = [marker.decode() for marker in FORBIDDEN if marker in raw]
    report = {
        "evidence_scope": "raw byte markers only; not call-graph reachability proof",
        "path": str(args.binary),
        "size_bytes": len(raw),
        "size_limit": CORE_LIMIT,
        "size_ok": len(raw) <= CORE_LIMIT,
        "sha256": hashlib.sha256(raw).hexdigest(),
        "required_markers": [marker.decode() for marker in REQUIRED],
        "missing_required_markers": missing,
        "forbidden_markers": [marker.decode() for marker in FORBIDDEN],
        "linked_forbidden_markers": linked,
        "ok": not missing and not linked and len(raw) <= CORE_LIMIT,
    }
    if args.runtime:
        runtime_raw = args.runtime.read_bytes()
        runtime_missing = [marker.decode() for marker in RUNTIME_REQUIRED if marker not in runtime_raw]
        runtime_linked = [marker.decode() for marker in RUNTIME_FORBIDDEN if marker in runtime_raw]
        report["runtime"] = {
            "evidence_scope": "raw byte markers only; not call-graph reachability proof",
            "path": str(args.runtime),
            "size_bytes": len(runtime_raw),
            "size_limit": RUNTIME_LIMIT,
            "size_ok": len(runtime_raw) <= RUNTIME_LIMIT,
            "sha256": hashlib.sha256(runtime_raw).hexdigest(),
            "required_markers": [marker.decode() for marker in RUNTIME_REQUIRED],
            "missing_required_markers": runtime_missing,
            "forbidden_markers": [marker.decode() for marker in RUNTIME_FORBIDDEN],
            "linked_forbidden_markers": runtime_linked,
            "ok": not runtime_missing and not runtime_linked and len(runtime_raw) <= RUNTIME_LIMIT,
        }
        report["ok"] = report["ok"] and report["runtime"]["ok"]
    if args.acp:
        acp_raw = args.acp.read_bytes()
        acp_missing = [marker.decode() for marker in ACP_REQUIRED if marker not in acp_raw]
        acp_linked = [marker.decode() for marker in ACP_FORBIDDEN if marker in acp_raw]
        report["acp"] = {
            "evidence_scope": "raw byte markers only; not call-graph reachability proof",
            "path": str(args.acp),
            "size_bytes": len(acp_raw),
            "size_limit": ACP_LIMIT,
            "size_ok": len(acp_raw) <= ACP_LIMIT,
            "sha256": hashlib.sha256(acp_raw).hexdigest(),
            "required_markers": [marker.decode() for marker in ACP_REQUIRED],
            "missing_required_markers": acp_missing,
            "forbidden_markers": [marker.decode() for marker in ACP_FORBIDDEN],
            "linked_forbidden_markers": acp_linked,
            "ok": not acp_missing and not acp_linked and len(acp_raw) <= ACP_LIMIT,
        }
        report["ok"] = report["ok"] and report["acp"]["ok"]
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report, indent=2))
    if not report["ok"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
