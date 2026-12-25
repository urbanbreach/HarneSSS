# HarneSSS showcase

Generated from real PTY captures of `harness` in an isolated temporary HOME/XDG and a toy workspace.
- `tui.png` — `harness tui --fake`, response to `inspect` (read_file → `MIT` → Done)
- `tui-help.png` — `/help` command list
- `tui-picker.png` — native `/pick` fuzzy file picker filtered with `gr`
- `cli-workflow.png` + `cli-transcript.txt` — real CLI outputs: installer, doctor, status, search, find, ask `--fake`
- `tui-demo.gif` / `tui-demo.mp4` — animated capture of typing, fake provider, `/help`, `/pick`

The `--fake` provider is deterministic (no network/model call). Re-run `python3 docs/showcase/build.py` (needs `tmux`, Pillow, `ffmpeg`, JetBrains Mono Nerd Font) to regenerate.
