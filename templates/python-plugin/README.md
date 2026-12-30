# Python plugin template

Copy this directory, rename the extension id, and keep the framed stdio loop
intact. `index.py` is a self-contained, dependency-free Python 3 starter
(standard library only, no SDK imports) with inline HNS1 framing/CRC32C. It
speaks protocol v3 while keeping the v1 hello envelope. The optional Python SDK
in `sdk/python` (`harness_ext`) remains available if you outgrow the inline
starter.

The shipped `manifest.json` pins `index.py` with its real SHA-256, so the
template is runnable as shipped. `harness extension init --language python`
scaffolds an equivalent starter.

1. Rename `py-plugin-template` in `index.py` and `manifest.json` and edit
   `index.py`; no SDK path adjustment is needed because the entry has no SDK
   dependency.
2. Make sure the entry is executable and regenerate the manifest hash:

   ```sh
   chmod +x index.py
   harness extension manifest \
     --entry index.py --id py-plugin-template --api-version 3 \
     --capabilities tools,commands,hooks --commands echo --hooks input \
     --out manifest.json
   ```

3. Install and exercise it (the host runs sidecars with a scrubbed environment
   whose `PATH` is `/usr/bin:/bin`; the `#!/usr/bin/env python3` shebang
   resolves `/usr/bin/python3`):

   ```sh
   harness extension install manifest.json index.py --json
   harness extension call py-plugin-template tools list '{}' --json
   harness extension call py-plugin-template tools call '{"name":"echo_text","arguments":{"text":"hi"}}' --json
   harness extension call py-plugin-template commands call '{"name":"echo","arguments":"hi"}' --json
   harness extension hooks dispatch input '{"text":"deny"}' --json
   ```

The starter implements an `echo_text` tool (with tool metadata), an `echo`
command, and an `input` hook (denying `{"text":"deny"}`). The Python SDK
exposes the full context API (`ctx.session_manager`, `ctx.model_registry`,
`ctx.tools`, `ctx.execute_tool()`, dialog options
(`timeout_ms`/`blocked_kind`), and the newer UI/theme/autocomplete/terminal
input helpers), plus `action` and `registry` callbacks when those capabilities
are declared. See `sdk/python/README.md` and `docs/plugin-authoring.md` for the
complete protocol v3 context, callback, and registry API.
