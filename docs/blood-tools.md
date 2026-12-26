# Blood tools and backends

Model tool schemas use the Blood names:

| Tool | Purpose | Optional classic adapter |
|---|---|---|
| `bread` | Read bounded workspace files | — |
| `blist` | List workspace entries | — |
| `bwrite` | Write/edit files with permission gating | — |
| `bshell` | Run shell commands with bounds and approvals | — |
| `bgrep` | Regex content search | `ripgrep` via `search`/`bgrep` CLI |
| `bfind` | File discovery with ignore/depth/sort semantics | `fd` |
| `bjson` | JSON query/transform/canonicalization | `jq` |
| `bpick` | Deterministic fuzzy picker | `fzf` |
| `bdiff` | Structured diff/edit verification | `git` |
| `bweb` | Approved web-search/HTTP capability, off by default | — |

Legacy model/CLI names (`read_file`, `list_files`, `write_file`, `shell`,
`search`, `find`, `json`, `pick`, `diff`, `web_search`) remain accepted as input
aliases and normalize to the same permissioned actions. `harness tool NAME
JSON_ARGS --workspace PATH [--yes] [--json]` is the direct tool bridge.

Optional backends are explicit installer selections; no silent fallback occurs.
Conformance and modular differential suites live under `tests/` and `bench/`
(`search_conformance.py`, `find_conformance.py`, `json_conformance.py`,
`pick_conformance.py`, `diff_conformance.py`, `web_search_conformance.py` and
modular variants). Web search remains disabled unless explicitly configured
through Custom selection with trusted auth metadata and approval.
