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

CORE_LIMIT = 2_097_152
REQUIRED = (
    b"harness/installer/config.json",
    b"--harness-internal-manager-delegate",
    b"HARNESS_MANAGER_DELEGATING=1",
    b"harness-manager output exceeds the delegate limit",
    b"harness.app:harness.app.extension_delegate",
    b"--harness-internal-runtime-delegate",
    b"HARNESS_RUNTIME_DELEGATING",
    b"harness.app:harness.app.runtime_delegate",
    b"harness.app:harness.app.parse_installer_status",
    b"harness.app:harness.app.encode_status",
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
)
RUNTIME_REQUIRED = (
    b"harness.app:harness.app.ui.tui_main",
    b"harness.app:harness.app.ui.draw_view",
    b"harness.app:harness.app.decode_content_instructions",
    # A2 resolve_startup_instructions delegates through this shared body.
    b"harness.app:harness.app.resolve_blocks_at_timeout",
    b"harness:harness.agent.outgoing_messages",
    b"harness.app:harness.app.parse_slash_command",
    b"harness.app:harness.app.parse_command_args",
    b"harness.app:harness.app.expand_prompt",
    b"harness.app:harness.app.scan_prompt_candidates",
    b"harness.app:harness.app.valid_prompt_id",
    b"harness.app:harness.app.fetch_prompt",
    b"harness.app:harness.app.fetch_prompt_timeout",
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
)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("binary", type=Path)
    parser.add_argument("--runtime", type=Path)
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
            "size_limit": CORE_LIMIT,
            "size_ok": len(runtime_raw) <= CORE_LIMIT,
            "sha256": hashlib.sha256(runtime_raw).hexdigest(),
            "required_markers": [marker.decode() for marker in RUNTIME_REQUIRED],
            "missing_required_markers": runtime_missing,
            "forbidden_markers": [marker.decode() for marker in RUNTIME_FORBIDDEN],
            "linked_forbidden_markers": runtime_linked,
            "ok": not runtime_missing and not runtime_linked and len(runtime_raw) <= CORE_LIMIT,
        }
        report["ok"] = report["ok"] and report["runtime"]["ok"]
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report, indent=2))
    if not report["ok"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
