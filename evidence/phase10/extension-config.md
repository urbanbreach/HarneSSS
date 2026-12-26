# Strict plugin config schemas (Phase 10)

`content.extension-config` is implemented by `app/extension_config.blood` with
manager-mediated runtime UI access:

- Manifest decoding validates a strict JSON Schema subset for `config_schema`:
  `type: "object"`, `properties` (max 64), optional `required`, optional
  `additionalProperties: false`, and string/integer/boolean properties with
  bounded `enum`, `minimum`/`maximum`, `minLength`/`maxLength`, and printable
  `description`. Unknown/duplicate keys, invalid names, fractional numbers,
  credential markers, and unsupported types fail closed.
- Values are stored per plugin at
  `$XDG_CONFIG_HOME/harness/extension-config/<id>.json`, created component-wise
  without following symlinks, directory mode 0700, file mode 0600, atomic
  replacement. Reads reject symlinks, non-regular files, wrong modes, duplicate
  keys, unknown keys, type mismatches, and corrupt JSON.
- CLI (`harness extension config ID`): renders all schema fields and values
  (`--schema`, `--json`), applies validated `KEY=VALUE` assignments, requires
  complete required fields when writing, rejects unknown/out-of-range values
  without touching the stored file, supports `--reset`, and fails closed when
  the schema or stored config is invalid.
- Runtime settings UI: `menu_rebuild_settings` asks the fixed sibling manager
  for bounded `extension config-rows` rows (the runtime never links extension
  lock/schema parsing), renders field labels, masked/config values, constraints,
  and required markers, and offers a reload item. Boolean/enum fields cycle via
  `extension config-cycle`; invalid manager output or corrupt configs render an
  explicit invalid row instead of values.

Verification: `blood test app/extension_config_tests.blood`,
`blood test app/ui/run_tests.blood -k "plugin config"`,
`python3 tests/extension_integration.py ./harness`.

Fixture: `evidence/phase10/config-schema.json`.
