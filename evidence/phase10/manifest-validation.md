# Extension manifest validation evidence (Phase 10)

`app/extensions.blood` defines strict `ExtensionManifest` validation and
deny-unknown-fields lock serialization. Manifests declare:

- `id`, `version`, `api_version` (API 1 and 2 accepted; unknown versions fail)
- `entry_point`, `capabilities` (strict allowlist, no duplicates)
- declarative `permissions` (strict allowlist, no duplicates)
- `dependencies` (`id@version` syntax, bounded)
- 64-hex `sha256` integrity pin
- strict `config_schema` JSON object; secrets/default rejection checks

Unknown fields, invalid IDs/versions, duplicate capabilities/permissions,
bad hashes, invalid schemas, and invalid API versions fail closed.
`blood test app/extensions_tests.blood` exercises these validations, v1/v2
upgrade/conflict behavior, and dependency ordering. Separate parity rows track
runtime registration of v2 tool/command/hook/provider/UI capabilities.
