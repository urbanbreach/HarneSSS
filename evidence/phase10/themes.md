# Theme discovery, validation, and application (Phase 10 / Phase 15)

- **Built-ins:** `dark`, `light`, and `system` (derived from `COLORFGBG` or
  workspace/terminal background probes) are always available.
- **User/project JSON themes:** `<config home>/harness/themes/<name>.json` and
  `<workspace>/.harness/themes/<name>.json` decode strictly (known keys only,
  required semantic roles, hex/palette/oklch/okhsl validation, vars acyclic,
  optional fallback roles, bounded 256 KiB, no symlinks). Workspace files
  override user files; an invalid higher-precedence file fails closed instead
  of falling back.
- **Package JSON themes:** `<packages root>/<package>/themes/<name>.json` under
  `<workspace>/.harness/packages` and `<config home>/harness/packages`.
  Workspace package themes override user package themes; packages are visited
  in sorted name order and within a name the first package file wins, while an
  invalid first match fails closed. Direct workspace/user `<name>.json` themes
  override package themes. Package directories and `themes/` directories must
  be real directories (symlinks skipped) and names are bounded/safe.
- **Discovery and reload:** `available_themes` deduplicates and sorts built-ins,
  direct themes, and package themes, excluding files that fail strict decode.
  TUI `/reload` and theme-picker selection reread the active file, so edits,
  removals, and package swaps apply live; `export --format html --theme NAME`
  resolves the same stack.
- **Fixtures/tests:** `evidence/phase10/theme-fixtures/package-theme.json` and
  `invalid-theme.json`; `app/ui/theme_tests.blood`, `app/ui/run_tests.blood`,
  `tests/export_integration.py`.
