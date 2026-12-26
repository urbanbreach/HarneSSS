# Prompt template file fixtures

- `project-note.md` → `<workspace>/.harness/prompts/project-note.md` (requires exact workspace trust)
- `user-note.md` → `<config home>/harness/prompts/user-note.md`
- `package-note.md` → package prompt roots:
  `<workspace>/.harness/packages/<pkg>/prompts/<name>.md` or
  `<config home>/harness/packages/<pkg>/prompts/<name>.md`
- Malformed frontmatter fails commands and expansion closed.

Precedence: workspace direct files > user direct files > selected content-store
prompts > workspace package prompts > user package prompts; first ID wins.
