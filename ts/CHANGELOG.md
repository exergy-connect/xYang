# Changelog — `@exergy-connect/xyang`

All notable changes to the TypeScript implementation in [`ts/`](.) are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this package adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

For the Python `xyang` package, see the repository root [CHANGELOG.md](../CHANGELOG.md).

## [Unreleased]

## [1.0.14] — 2026-12-10

### Fixed

- Configuration emission evaluates YANG `when` conditions, including those on augments. A false condition suppresses the node and its schema defaults and rejects data supplied for that node. ([#311](https://github.com/exergy-connect/xYang/issues/311))

## [1.0.13] — 2026-12-04

### Added

- `validate --emit-config=c|zig|rust` generates source constants from validated datastore values and schema defaults; `--emit-path` selects an atomic file destination or stdout. Zig source uses nested namespaces such as `config.server.port`.

## [1.0.12] — 2026-12-03

### Added

- Support `xt:utf8-length()` in `must` and `when` to measure string values in UTF-8 bytes.

## [1.0.11] — 2026-12-03

### Added

- Support XPath descendant traversal (`//`) in YANG constraints (#297).
- Validate multiple positional JSON datastore files together with `xyang-ts validate`.

### Fixed

- Compare boolean leaf values to quoted strings using their canonical XPath string values (#300).

## [1.0.10] — 2026-12-01

### Added

- Validate flat `path=value` reports with `validate --input-format flat`, including grouped leaf assignments and line-numbered diagnostics.
- Use `xt:mandatory-by-default` to require descendant leaves with explicit opt-outs. JSON Schema export records those requirements in `required`.

## [1.0.9] — 2026-11-21

### Added

- Plain JSON Schema export: `generateJsonSchema(module, { xYang: false })` and `xyang-ts convert --no-x-yang` omit the `x-yang` and `x-fraction-digits` extension keywords, also for a subtree `path`. Data names in `properties`, `patternProperties`, `$defs` and `dependentSchemas` stay, even when a YANG node is named `x-…`. The result is for other JSON Schema tools; `parseJsonSchema` cannot read it back.

## [1.0.8] — 2026-11-21

### Added

- `{ canonical: true }` (CLI `--canonical`, with `nativeJson: true`) validates a native instance that is already in canonical form as written, without building a projected copy. A false claim is reported as `canonical` errors at the input pointer only. A synthetic 1000-node Netlab ring validates in about 16 ms instead of 30 ms, with about 17 MiB instead of 29 MiB extra peak memory (#262).

### Changed

- Reuse `if-feature` evaluation for repeated schema nodes during validation (#263).
- Validation uses cached schema dispatch plans to visit present members and absent nodes that require checks (#261).

- Reuse member names and skip empty feature checks during document validation (#263).
- Absolute leafref, `must` and `when` paths without context-dependent predicates are evaluated once per validation (as in Python), and each leafref's target value set is kept with the cached node-set. A synthetic 1000-node Netlab ring validates in about 38 ms instead of about 370 ms (#260).

### Fixed

- Leafref membership is exact: the string `"1"` no longer matches a number target `1` (#265).

## [1.0.7] — 2026-11-20

### Fixed

- Preserve inherited string patterns on imported typedef chains when exporting and reloading native JSON schemas (#256).

## [1.0.6] — 2026-11-20

### Fixed

- Children of a node added by `augment` are named relative to that node's module (RFC 7951 §4). A keyed list augmented into another module accepts its key as `name`, in RFC 7951 and in native JSON, including a native dict keyed by the key value.

## [1.0.5] — 2026-11-18

### Added

- Export a selected data subtree as JSON Schema with diagnostics for constraints that cannot be retained, optional per-module feature selection, and a lab.net WebMCP topology submission example.

- Package the shared `xyang-transform` extension module and execute its model-defined normalization and dotted-key expansion rules.

### Changed

- **Breaking:** `generateJsonSchema` now returns `{ schema, diagnostics }`; use `.schema` to obtain the previous result.

### Fixed

- Preserve an enumeration value's description in the JSON Schema, and copy a description that already exists on a typedef or enumeration onto a subtree schema node that has none.

- Preserve `if-feature` on `enum` and `bit`, reject a value whose feature is disabled, and omit a disabled enumeration value from a feature-filtered subtree schema ([#243](https://github.com/exergy-connect/xYang/issues/243)).

## [1.0.4] — 2026-11-16

### Added

- JSON-LD context and vocabulary exports (`generate_jsonld_context` / `generate_jsonld_vocab`, TypeScript camelCase equivalents, CLI `convert --jsonld` / `--jsonld-vocab`), with scoped terms, portable `xyang-jsonld` extensions, and schema.org/Wikidata/unit compatibility mappings. Includes a reproducible example and Linked Data expansion tests ([#229](https://github.com/exergy-connect/xYang/issues/229)).

- Native numeric JSON Schema export (`native_json=True` / `nativeJson: true`, CLI `convert --native-json`): emit int64/uint64 integers and decimal64 numbers with bounds, disjoint ranges, and fraction-digit `multipleOf`; retain `x-yang` type metadata for round trips ([#226](https://github.com/exergy-connect/xYang/issues/226)).

- Accept opaque JSON-LD and JSON Schema annotation families at every instance object by default; add independent API and CLI opt-outs and matching `patternProperties` in exported object schemas ([#225](https://github.com/exergy-connect/xYang/issues/225)).

- Optional schema resource ID for JSON Schema export (`schema_id` / `schemaId`, CLI `convert --schema-id`); the YANG namespace remains unchanged ([#227](https://github.com/exergy-connect/xYang/issues/227)).

### Fixed

- Require list key leaves in instance validation and exported JSON Schema, while preserving their implicit requirement in native JSON round trips ([#224](https://github.com/exergy-connect/xYang/issues/224)).

## [1.0.3] — 2026-11-14

### Removed

- **Deprecated TypeScript snake_case aliases:** `YangStatementList.find_statement`, `YangStatementList.get_all_leaves`, `YangValidator.enable_extension`, and the `YangParser` options `expand_uses` and `include_path`. They have warned since 1.0.0 that they would be removed in the next release. Use `findStatement`, `getAllLeaves`, `enableExtension`, `expandUses`, and `includePath`.

### Fixed

- Huawei NE8000 8.22.0 load fixes (#186-#196, #202-#204, #214-#217); see the root CHANGELOG.md.

## [1.0.2] — 2026-11-13

### Fixed

- **Typedef scope:** nested typedefs are visible only in their declaration context and descendants. Lookup checks scope during existing resolution, including imported groupings and includes. Native JSON preserves scope restrictions in global `$defs` with optional `x-yang.scope`, `x-yang.name`, and reference context metadata, and rejects scoped reference restrictions that cannot be exported without loss.

### Changed

- **Type AST storage:** specialized `YangTypeStmt` subclasses hold only attributes relevant to their type family. Range and length metadata uses restriction objects, and optional fields and pattern lists are allocated when needed. Use `createTypeStmt` to construct the appropriate specialized type. Normalized statement types form a sparse discriminated union.
- **Statement field definitions:** `YangStatementInit` and `YangStatement` share common fields while retaining separate input and normalized runtime types. Unused optional statement properties no longer occupy runtime objects.

## [1.0.1] — 2026-11-13

### Removed

- **QuickJS standalone binaries:** removed the QuickJS build scripts, shims, vendored license, and release workflow in favor of the native Zig `xyang-zig` binaries. Updated runtime and release documentation. Migrate standalone asset/executable names to `xyang-zig-<platform>`; `convert` now writes a `.yang.json` file (or `-o PATH`) instead of printing JSON Schema to stdout. The npm CLI and browser bundles remain available.

### Added

- **Native JSON: RFC 8791 structures** ([#164](https://github.com/exergy-connect/xYang/issues/164), [#161](https://github.com/exergy-connect/xYang/issues/161)): the #162 refusal was removed. `xyang-ts convert` writes the same form as Python for `sx:structure` and `sx:augment-structure` and no longer throws `YangExportError` for them. A structure is an extension invocation whose body uses the normal node encoding. A same-module `sx:augment-structure` is merged, with `augment-structure` and any merged `if-feature` and `when` on each added node, and is not applied again on reload. A cross-module `sx:augment-structure` is the invocation, with the imported structure on that import's `x-yang.imports` stub; reload applies it once. Applying the callbacks again does not add the nodes twice. Any other extension with an apply callback and no JSON form still fails. Shared cases `modules/json-form-*-164`.
- **Native JSON: extension definitions and invocations** ([#161](https://github.com/exergy-connect/xYang/issues/161)): `xyang-ts convert` writes the same form as Python. Root `x-yang.extension` carries this module's definitions; an imported extension this module invokes travels on that import's `x-yang.imports` stub. Invocations are `x-yang.extensions` (`{"name": "prefix:ext", "argument": "..."}`, source order, nested body kept) on containers, lists, leaves, leaf-lists, choices, cases, typedefs, identities, rpcs and their input and output, and the module. `parseJsonSchema` restores them, and generating again reproduces the JSON. RFC 8791 `sx:structure` and `sx:augment-structure` round-trip ([#164](https://github.com/exergy-connect/xYang/issues/164)); the #162 refusal was removed. Any other invocation the form cannot carry fails the same way.
- **Native JSON: imported identity bases and augments** ([#158](https://github.com/exergy-connect/xYang/issues/158)): `xyang-ts convert` now writes the same form as Python for a module whose identities derive from an imported identity or that augments a node of an imported grouping, and `parseJsonSchema` loads it without files. Root `x-yang.imports` carries the imported identities the module needs, keyed by the importing prefix; `identityref` is now `$ref` (or `allOf` of `$ref`s) to an entry that exists, as in Python (it was a bare `string`); identity enums are `prefix:name`, identities always have `bases`, and identity `description` and `if-feature` are kept (the TypeScript AST dropped them). Own-module `augment` statements are merged into the tree, so `args` no longer exports as an empty `properties`. A construct the form cannot carry throws `YangExportError` and `xyang-ts convert` exits 2 with nothing on stdout. `identityref` bases resolve in the module that wrote the `type` (`scope_module`). Shared cases `modules/json-form-*` run from `.yang` and from the reloaded form and compare the generated JSON with `expected.yang.json`; `test/native-json-imports.test.ts`. In `examples/mcp-interface` 1 of 12 rpc cases and 0 of 14 sessions matched the source result from `.yang.json` before; now 12 of 12 and 14 of 14.
- **Discoverable CLI help** ([#153](https://github.com/exergy-connect/xYang/issues/153)): `xyang-ts --help` / `-h` and `xyang-ts <command> --help` / `-h` print usage, options, defaults, value forms, and examples to stdout and exit 0, with no module or data file. Unknown commands, unknown flags, and missing option values exit 2. Options and help share one registry in `src/cli/args.ts`: add a flag there (`name`, `help`, and `apply`) and help lists it. `--action`, `--output`, and `--context` are on that registry. There is still no `--version`, and `convert` still writes JSON Schema to stdout with no `-o`.
- **Validate rpc and action input and output** ([#149](https://github.com/exergy-connect/xYang/issues/149)): `validate(module, data, { rpc | action, direction, context })`, `YangValidator.validate` / `validateDetailed` with the same options, and `xyang-ts validate --rpc NAME | --action PATH [--output] [--context data.json]`, with the same results as Python. Actions (RFC 7950 §7.15) are parsed (no longer skipped), exported as `x-yang.actions` and targeted by their RFC 8040 §3.5.3 data resource identifier; the action node sits under the selected container or list instance in the accessible tree (RFC 7950 §6.4.1). The context is validated first and its issues carry `document: "context"`; a missing parent instance is `action-parent`; the wrapper error is `operation-wrapper`. Usage errors throw and the CLI exits 2. New exported types `ValidateCallOptions`, `OperationOptions`, `OperationDirection`; `ValidationIssue` gains optional `document`; `iterInstance` accepts `parentModule` and `atRoot`. Shared cases `operations/*`.
- **Prefixed XPath node names** ([#152](https://github.com/exergy-connect/xYang/issues/152)): `prefix:name` steps in `must`, `when` and leafref paths now resolve, as in Python: bound in the module that wrote the expression (recorded as `xpath_prefixes`, also on leafref types), matched against the child that module defines, unprefixed steps unchanged, an undeclared prefix a load error. Issue paths for members another module augments in now carry its prefix (`/m:top/other:ext`), so the two `wildcard-prefix` `xfail`s are gone. A `type` records `scope_module` and resolves its typedef there through the parser's `module_registry`, so imported groupings and typedefs keep their bindings; a leafref or instance-identifier behind a typedef is now checked (it was silently skipped). The native JSON form records `xpath-prefixes`, qualifies augmented members and inlines typedefs of other modules, byte-identical to Python. Shared cases `xpath/prefixed-*`, `references/leafref-prefixed`.
- **XPath wildcard node tests** ([#147](https://github.com/exergy-connect/xYang/issues/147)): `must` and `when` accept `*` and `prefix:*`, as in Python. The tokenizer applies XPath 1.0 §3.7 to tell the node test from multiplication; `prefix:*` binds to a module when the statement is parsed (an unknown prefix is a load error) and the binding is kept on the statement, so an expression an augmenting module wrote resolves its own prefixes. Wildcards in schema paths are rejected. Known gap: TypeScript reports the path of a node augmented in by another module without its module prefix (`/m:top/ext`), so two `wildcard-prefix` instances are `xfail` for `ts`. Shared cases `xpath/wildcard*`.
- **Audit engagement example:** `test/ontology_audit_example.test.ts` validates the fictional audit example in `examples/ontology-hypergraph` and asserts the exact errors in its `fixtures/expected-errors.json` for all 22 invalid projections, the same as Python. These cover fact-checked breach declarations, outcomes and findings that must agree with the facts, numeric time ordering and evidence age, collection provenance, reviewer independence, role cardinality, and references. Pull-request `npm test` does not run this file; `npm run test:ontology` does, and so does a published release.
- **Agent skills:** the repository skill `skills/xyang-validate/SKILL.md` documents `xyang-ts validate --format json`, its exit codes, `validate` / `validateDetailed`, `{ nativeJson: true }`, `--features`, the `xyang-ts` Action, `@exergy-connect/xyang/browser`, and QuickJS binaries. It notes that parsed modules are typed objects with no `.data`, and that the type registry is not a package export. `skills/xyang-model/SKILL.md` now runs the CLI with `npx -p @exergy-connect/xyang xyang-ts`; `npx xyang-ts` names a package that does not exist.

### Changed

- **Ontology example tests run on release** ([#154](https://github.com/exergy-connect/xYang/issues/154)): `npm test` excludes `test/ontology_audit_example.test.ts`. `npm run test:ontology` runs it, locally and on `release: published`. The 400-case target is unchanged.
- **Test suite consolidated** ([#154](https://github.com/exergy-connect/xYang/issues/154)): TypeScript-only tests went from 507 to 372. Their mirrored validation scenarios now run as shared cases in `tests/cases` (510 → 627 instances, run by both runtimes). `vitest run` has 999 tests instead of 1,017 and takes 7.5 s instead of 8.7 s. Models load once per file (`beforeAll`). Counts, blockers for the 400-case target, and the traceability map are in [`docs/test-consolidation-154.md`](../docs/test-consolidation-154.md). No library code changed.

### Fixed

- **Leaf-list `leafref`** ([#145](https://github.com/exergy-connect/xYang/issues/145)): the shared case `references/leafref-leaf-list` checks that a relative `leafref` on a nested or direct `leaf-list` accepts existing sibling list keys and rejects dangling items, with an ordinary leaf and an absolute `leaf-list` as controls. TypeScript already started the path at the item; Python did not and now matches. No TypeScript source change.
- **Typedef names** ([#142](https://github.com/exergy-connect/xYang/issues/142)): shared cases `types/typedef-builtin-like-names` and `types/typedef-builtin-like-names-imported` check that a typedef named `date`, `date-and-time`, or `identifier` keeps its `pattern` and `length`, directly, through a derived typedef, under a narrowing `type`, and when imported with a prefix. TypeScript already enforced them; Python did not and now matches.
- **Docs:** `qjs/README.md` lists `--format`, `--native-json`, and `--features` among the binary's flags and no longer calls `--format json` a follow-up.
- **QuickJS binaries:** the release workflow that builds the `xyang-ts` QuickJS executables runs on `ubuntu-24.04`. On `ubuntu-latest` (Ubuntu 26.04) `qemu-user-static` cannot be installed, so the v1.0.0 run built no binaries. The build and smoke tests are unchanged.

## [1.0.0] — 2026-11-11

Changes since 0.1.11. Breaking changes for upgrading code and data:

- `json/integer-bounds.ts` is removed; import from `types/registry` (below).
- `YangModule.data` and `YangStatement.data` are removed (see Changed).
- Statement bodies reject keywords their parent does not accept, and statement arguments are stricter (`yang-version`, `value`, `min-elements` / `max-elements`, boolean arguments).
- Validation is stricter in several places listed under Fixed, including JSON strings for 8/16/32-bit integers, `min-elements` on absent nodes, `unique`, and `identityref` values.
- The `xyang-ts` GitHub Action takes `version` instead of `ref`, and `path` / `xyang-root` are removed.

### Removed

- **Breaking:** `json/integer-bounds.ts` is removed. There is no compatibility re-export. Import `YANG_INTEGER_BOUNDS`, `YANG_INTEGER_BUILTIN_NAMES`, `jsonIntegerBoundsForBuiltin`, and `yangIntegerFromJsonBounds` from `types/registry`. Integer bounds behavior is unchanged.

### Added

- **Release benchmark:** `bench/worker.ts` (bundled by `scripts/build-bench-worker.mjs`) is the TypeScript side of the repository benchmark `benchmarks/release_bench.py`, which measures warm parse and validation time, peak RSS (from separate fresh processes that run one operation each), and source lines for both implementations on the same inputs and refreshes the README benchmark section on release. See [`benchmarks/README.md`](../benchmarks/README.md).

### Changed

- **Parser keyword dispatch:** `parser/dispatch-registry` is the same parent → substatement table as Python. Statement bodies use it, so an unknown keyword under `typedef`, `leaf`, and the other parents raises `YangSyntaxError` naming the parent and the keyword. A prefixed extension under `typedef` parses. Import and include still skip an unknown body statement instead of raising ([#121](https://github.com/exergy-connect/xYang/issues/121)).

### Fixed

- **Boolean arguments:** `mandatory`, `config`, `require-instance`, and `yin-element` accept quoted and unquoted `true` and `false`, matching Python. Any other value, including `TRUE`, `yes`, `1`, and a missing argument, is a `YangSyntaxError` naming the statement and the value.
- **`range` and `length` bodies:** `range` and `length` accept `description`, `reference`, `error-message`, and `error-app-tag`, plus a prefixed extension, matching Python. An unknown child is a `YangSyntaxError`. The constraint string is unchanged, and `error-message` / `error-app-tag` are reported on a miss.
- **Types:** `YangTokenType` is a const object, so its type includes punctuation such as `"+"`. `Array.includes` rejected that wider type, and `YangTokenType.INPUT` is not a type. `hasTokenType` does the same membership check and narrows, and input/output parameters use `typeof YangTokenType.INPUT`. `tsc --noEmit` passes. The checks are unchanged.
- **Validation:** a string leaf or leaf-list entry reports every restriction violation, in Python's order: `length`, then each failing `pattern`, then `enum`. `TypeChecker.validate` returns `(code, message)` pairs and `DocumentValidator` records each pair, so those codes are not inferred with `codeForMessage`. `TypeSystem.validate` remains `[boolean, string | null]` and is a thin wrapper that returns the first message (`TypeSystem.issues` returns the full list). The shared case `length and pattern both violated` passes ([#119](https://github.com/exergy-connect/xYang/issues/119)).
- **`enum` names:** an unquoted enum name such as `enum 100GE` or `enum 50|100GE` (`huawei-ifm.yang`) is read as one argument, matching Python. The tokenizer no longer drops characters it does not recognize: they are part of an unquoted argument, and a parse error anywhere else.
- **Substatements:** a prefixed extension in a `type` body, `units` on a `typedef` (copied onto leafs that do not set their own), module `reference`, submodule `organization` / `contact` / `description` / `reference`, `type` in an extension invocation, `default` in a `choice`, and `grouping` in a `container` (lexical scope) match Python. The same typedef reached again through an include is one definition, not a duplicate. ([#116](https://github.com/exergy-connect/xYang/issues/116))
- **Statement arguments:** a statement argument is one string: a quoted string (with `+` concatenation) or an unquoted run up to whitespace, `;`, or `{`, including `:`, `/`, `.`, and digits. `yang-version` must be `1` or `1.1`, `value` must be an integer, and `min-elements` / `max-elements` must be an integer or `unbounded`. Any other value is a `YangSyntaxError` naming the statement and the value, matching Python ([#115](https://github.com/exergy-connect/xYang/issues/115)).
- JSON Schema export types int64/uint64/decimal64 as RFC 7951 strings (#63).
- **Numeric strings for 8/16/32-bit integers:** `int8`, `int16`, `int32`, `uint8`, `uint16`, and `uint32` reject a JSON string with `Expected integer, got string`, matching Python and the exported `"type": "integer"` schema. The shared cross-check requires the generated schema and the validator to agree ([#63](https://github.com/exergy-connect/xYang/issues/63)).
- **RFC 8791 structure instances:** a structure is a top-level data node, written `msg` or `m:msg`. Error paths are JSON Pointers into that member (`/m:msg/n`, `/msg/n`), matching Python ([#78](https://github.com/exergy-connect/xYang/issues/78)).
- **`empty` encoding:** shared cases confirm that `[null]` is the only valid RFC 7951 value, and `null`, `true`, and `""` are `type` errors ([#59](https://github.com/exergy-connect/xYang/issues/59)).
- **Duplicate list keys:** a duplicate key is still reported once at the list, and the entries are validated anyway, so errors inside an entry are no longer hidden ([#67](https://github.com/exergy-connect/xYang/issues/67)).
- **Error paths:** errors point at the right node, matching Python. An unknown field is reported at the member (`top.b: Unknown field 'b'`, and `zzz: ...` at the root), and `choice` / `case` names no longer appear in paths, so a leaf inside a case is `top.port` and choice errors are at the parent data node `top`. JSON Pointers in `validateDetailed` follow the same rule ([#60](https://github.com/exergy-connect/xYang/issues/60)).
- **`min-elements` on absent nodes:** `min-elements` applies to an absent list or leaf-list (count 0) when its parent exists and its `when` / `if-feature` are active (RFC 7950 §7.7.5). An absent non-presence container is validated as `{}`, so nested mandatory leaves and lists below it are reported too, matching Python. Data that omitted such nodes now fails validation ([#57](https://github.com/exergy-connect/xYang/issues/57)).
- **`unique`:** the `unique` statement is enforced, matching Python. Lists carry `data.unique: string[][]` (descendant paths, prefixes stripped); entries missing any leaf of a set are ignored, and equal values give one `unique` error per set at the list. The native JSON form carries it as `x-yang.unique` ([#58](https://github.com/exergy-connect/xYang/issues/58)).
- **`identityref` values:** identityref values are validated, matching Python: an unknown identity or one not derived from every base is an `identityref` error (direct, through a typedef, or as a union member). Values follow RFC 7951 §6.8: a bare `name` resolves in the leaf's module, and `modname:name` uses the module name, not the prefix (`resolveIdentityValue`). The instance-value argument of `derived-from()` / `derived-from-or-self()` uses the same rule ([#53](https://github.com/exergy-connect/xYang/issues/53)).
- **XSD `pattern` regexes:** a YANG `pattern` is translated from XSD (RFC 7950 §9.4.5) by `translateXsdRegex` when the module loads and compiled with the `u` flag, matching Python. `\p{L}+` now accepts `héllo`. `\p{X}` / `\P{X}`, `\i` / `\c` / `\I` / `\C`, and the XSD meanings of `.`, `\d`, `\s`, `\w` are supported; `^` / `$` are literal characters. Block escapes, class subtraction, and other non-XSD syntax throw `YangSemanticError: unsupported XSD regex construct ...` ([#49](https://github.com/exergy-connect/xYang/issues/49)).
- **`deviate not-supported`:** the target node is removed when the module is built, including a node in an imported module. The removal is applied to a copy owned by the deviating module, so loading the target module again from the same parser cache still has that node. Data for the removed node is an unknown field on the copy. `deviate add`, `replace`, and `delete` are still skipped, with a warning that names the kind and the path ([#64](https://github.com/exergy-connect/xYang/issues/64)).
- **JSON Schema `convert`:** `description` is omitted when the YANG node has none, instead of `"description": ""`. A missing `description` is still read back as an empty string ([#83](https://github.com/exergy-connect/xYang/issues/83)).
- **`if-feature`:** an unquoted argument is accepted, including a prefixed name (`if-feature f;` and `if-feature m:f;`). Quoted and concatenated arguments are unchanged ([#65](https://github.com/exergy-connect/xYang/issues/65)).
- **Import revision-date:** when `import x { revision-date R; }` does not find `x@R.yang`, the parser warns with the file it opened (`import 'x' revision-date R not found; using ...`) instead of falling back silently. Search order matches Python: exact names in every directory, then the last sorted `x@*.yang` in the first directory that has one. A missing import reports `Could not find module` ([#66](https://github.com/exergy-connect/xYang/issues/66)).
- **`bits`:** a type that declares the same bit name twice is a parse error (`Duplicate bit name`), matching Python ([#93](https://github.com/exergy-connect/xYang/issues/93)).
- **XPath:** `+`, `-`, `*`, `div`, and `mod` are numeric operators (XPath 1.0). `div` and `mod` parse and evaluate, matching Python (`mod` is a truncating remainder). `+` does not concatenate strings ([#48](https://github.com/exergy-connect/xYang/issues/48)).
- **Include:** `include` loads the submodule and merges its data nodes, typedefs, identities, groupings, and features into the parent module. `belongs-to`, duplicate names, and circular includes are rejected ([#55](https://github.com/exergy-connect/xYang/issues/55)).
- **`augment` inside `uses`:** augment substatements are kept on the `uses` node and applied to the expanded grouping before `refine`, so a refine can target a node the augment added. `uses` of the module's own prefix resolves locally. Notification bodies validate like containers, and augmented nodes accept their RFC 7951 `module:name` member ([#62](https://github.com/exergy-connect/xYang/issues/62)).
- **Post-parse order:** uses expansion, then `augment`, then RFC 8791 extension indexing, and only when `expand_uses` is set. `sx:structure` indexing sees the expanded tree; with `expand_uses: false` the structure index is absent ([#75](https://github.com/exergy-connect/xYang/issues/75)).
- **Validation:** a `range`, `length`, or `pattern` on a `type` that names a typedef is applied after that typedef's own restrictions, so a derived typedef or a leaf can narrow a range. Multi-part `range` and `length` values were already enforced ([#54](https://github.com/exergy-connect/xYang/issues/54), [#56](https://github.com/exergy-connect/xYang/issues/56)).
- **JSON Schema import:** `parseJsonSchema` rejects a schema that has no root `x-yang` object, and a root property that has no `x-yang`, instead of returning a module with an empty name and no statements ([#80](https://github.com/exergy-connect/xYang/issues/80)).
- **XPath:** an unknown function name is a compile error (`xpath-unknown-function`), matching Python.
- **Validation:** enforce `min-elements` / `max-elements` on present lists and leaf-lists, matching Python (same error wording). Data that violates these bounds now fails validation.
- **Tests:** `npm test` runs the CLI from source, so a clean checkout no longer needs `npm run build` first.
- **CLI:** piped stdout and stderr are flushed before exit. `process.exit()` immediately after a large `write` was dropping everything past Node's 64 KiB pipe buffer, so `convert` of a realistic module was truncated when stdout was a pipe.

### Added

- **Documentation:** added docs/KEY-LEARNINGS.md.
- **Built-in type registry:** `ts/src/types/registry.ts` mirrors `src/xyang/types/registry.py`. JSON Schema export, import, and the integer value check call that table. `ts/src/json/type-constants.ts` keeps JSON Schema constants ([#113](https://github.com/exergy-connect/xYang/issues/113)).
- **Native JSON via `--native-json`:** `iterInstance` walks the input as written and yields one node per instance node (`stmt`, decoded `value`, input `pointer`, `children`). RFC 7951 is the default and is strict. Native mode is `{ nativeJson: true }` or `--native-json`: single-key lists keyed by value, JSON numbers for `int64` / `uint64` / `decimal64` (a number past 2^53 is a `type` error), and `empty` as `null`. There is no fallback between modes. New error codes: `ambiguous-name`, `key-mismatch`, `list-encoding`. The CLI no longer unwraps a qualified document root itself. The minified browser bundle uses the same default: strict RFC 7951, so a `uint64` JSON number is a `type` error unless `nativeJson` is set. This subsumes [#50](https://github.com/exergy-connect/xYang/issues/50) ([#95](https://github.com/exergy-connect/xYang/issues/95)).
- **XPath:** `contains()`, `starts-with()`, `substring-before()`, and `substring-after()` follow XPath 1.0, matching Python. String arguments use the same conversion as `string()`. An empty second argument makes `contains` and `starts-with` true, `substring-before` empty, and `substring-after` the whole source. The wrong number of arguments raises `XPathEvaluationError`, which validation reports as `xpath-error`. An unknown function name is still a compile error (`xpath-unknown-function`) ([#85](https://github.com/exergy-connect/xYang/issues/85)).
- **One-call validate and machine-readable CLI:** `validate(schema, data, { features, includePath })` returns the `validateDetailed` object (`schema` is a path or a parsed module). `xyang-ts validate` accepts `--format text|json`, `--features` (`{"module": ["feature"]}` or `null`), and `-` for stdin. `--format json` prints `{"valid", "errors": [{path, code, message}]}` on stdout and warnings on stderr. Exit codes are 0 valid, 1 invalid, and 2 for usage or schema/parse errors ([#82](https://github.com/exergy-connect/xYang/issues/82)).
- **Package metadata:** `keywords` on `@exergy-connect/xyang` ([#81](https://github.com/exergy-connect/xYang/issues/81)).
- **Structured validation errors:** `YangValidator.validateDetailed` returns `{valid, errors, warnings}`. Each issue is `{code, path, message, expression?, severity}` and `path` is a JSON Pointer. `validate()` string output is unchanged ([#79](https://github.com/exergy-connect/xYang/issues/79)).
- **Shared conformance cases:** `test/cases.test.ts` runs the language-neutral cases in [`tests/cases/`](../tests/cases/README.md).

### Changed

- **Breaking:** `YangModule.data` and `YangStatement.data` are removed. There is no deprecated alias and no `__class__` dict (`SerializedStatement`). Use the fields on the objects. Statement: `name`, `keyword`, `argument`, `description`, `reference`, `statements`, `type`, `mandatory`, `default`, `defaults`, `key`, `unique`, `min_elements`, `max_elements`, `config`, `if_features`, `when`, `presence`, `findStatement`. Module: `name`, `yangVersion`, `namespace`, `prefix`, `organization`, `contact`, `description`, `typedefs`, `identities`, `statements`, `import_prefixes`, `features`, `feature_if_features`, `extensions`, `extension_runtime`, `groupings`, `findStatement`. `ModuleData` is `YangModule`; pass the module to `reachableModuleData`, `evaluateIfFeatureExpression`, `stmtIfFeaturesSatisfied`, and `buildEnabledFeaturesMap` ([#120](https://github.com/exergy-connect/xYang/issues/120)).
- **Performance:** faster parsing and instance validation with the same results. `expandUses` no longer deep-clones imported modules it then replaces, and no longer re-clones each subtree at every nesting level. The instance iterator builds JSON Pointers incrementally and caches data nodes, name resolution, and typedef unwrapping per walk. Type-validation debug summaries are built only when tracing is on. `npm run bench` reproduces the timings (not run in CI). Median of 7 runs on one machine: parse of the 4 largest common modules 35.8 → 26.2 ms, `iterInstance` over 10k list entries 69.5 → 31.4 ms (RFC) and 65.6 → 24.6 ms (native), validation of the same instance 188.7 → 105.5 ms (RFC) and 179.2 → 88.0 ms (native).
- **Model:** `model.ts` is the runtime model. Repeated `statements` access returns the same `YangStatement` objects while the underlying array is the same object. The unused `core/module.ts` class is removed ([#73](https://github.com/exergy-connect/xYang/issues/73)).
- **Public names:** `YangParser` options are `expandUses` and `includePath`. `findStatement` and `getAllLeaves` are the real methods. `expand_uses`, `include_path`, `find_statement`, and `get_all_leaves` still work and warn once per process ([#72](https://github.com/exergy-connect/xYang/issues/72)).
- **Public names:** `YangValidator.enable_extension` still works and warns once per process. Use `enableExtension` ([#72](https://github.com/exergy-connect/xYang/issues/72)).
- **Validator:** removed unused `src/validator/path-builder.ts` and `src/validator/validation-error.ts` ([#76](https://github.com/exergy-connect/xYang/issues/76)).
- **Parse entry points:** `parseYangString` takes `{ filename, sourcePath, includePath, expandUses }` and can resolve imports. `parseYangFile` does not keep a process-lifetime module cache ([#77](https://github.com/exergy-connect/xYang/issues/77)).
- **Breaking:** GitHub Action `xyang-ts` input `ref` is replaced by `version` (a release tag, default `latest`). The action downloads the `xyang-ts.mjs` release asset instead of a committed bundle. The `path` input and `xyang-root` output are removed (#89).
- `artifacts/xyang-ts.mjs` and `docs/xyang.umd.min.js` are no longer committed. `npm run build:ci` still writes them locally; a published release attaches them (#89).

## [0.1.11] — 2026-11-06

### Added

- Export `inferRequiredFeatures(module, instance)` to infer a sorted, deduplicated list of module-qualified feature requirements from present instance elements, enclosing schema gates, and transitive prerequisites. Supports feature atoms and positive `and` conjunctions; rejects unknown members/features and unsupported expressions. Includes API documentation and tests.

## [0.1.10] — 2026-11-05

### Changed

- TypeScript validation rejects unknown fields at the document root and in all containers by default, matching the existing list-item and Python behavior. Choice/case nodes remain transparent; anydata/anyxml payload contents remain opaque unless separately validated.

### Added

- Public `@exergy-connect/xyang/browser` export: a self-contained browser ESM bundle with named exports, source map, and MIT license banner. The existing global IIFE remains available.

## [0.1.9] — 2026-11-04

### Changed

- **Build:** replace `tsup` with `tsdown` for the library, CLI, and declaration bundles (`tsdown.config.ts`). The browser IIFE is still built with esbuild.
- **TypeScript 7:** move the dev dependency from 6.x to 7.x and drop `ignoreDeprecations`. Declaration emit now goes through tsdown, which works with TypeScript 7.

## [0.1.8] — 2026-11-04

### Changed

- Version aligned with Python `xyang` **0.1.8**. No TypeScript behavior changes.

## [0.1.7] — 2026-07-20

### Changed

- **Tokenizer:** replace RegExp whitespace/digit/identifier checks with range helpers; emit single-char punctuation via a `Map` lookup instead of an if/else chain (`tokenizer.ts`).

### Fixed

- **Tokenizer:** normalize RFC 7950 quoted-string concatenation while lexing quoted strings, including descriptions in imported modules (`tokenizer.ts`, `imported_string_concatenation.test.ts`).

## [0.1.6] — 2026-07-16

### Changed

- **Identifier-refs at parse time:** `type`, `identity`/`base`, `identityref`/`base`, `uses`, and absolute `augment` paths store structured `{ prefix?, name }` refs (and `augment_path_segments`) instead of opaque `prefix:name` strings. Expanders and validators resolve those fields directly; `parseIdentifierRefAtom` is reserved for opaque boundaries (JSON Schema, RFC 7951 instance values, if-feature tokens). JSON Schema `x-yang.bases` still emits formatted strings for round-trip compatibility (`identifier-ref.ts`, parsers, `identity-graph.ts`, `augment-expand.ts`, `if-feature-eval.ts`, `json/*`).

### Added

- **Imported grouping expansion:** `expandUses` resolves `prefix:grouping` via `import_prefixes` (parity with Python); groupings retained after expand (`uses-expand.ts`, `imported_grouping.test.ts`).

## [0.1.5] — 2026-07-16

### Fixed

- **Imported typedef validation:** `TypeChecker` resolves `prefix:typedef` names via `import_prefixes` (e.g. `ntype:ipv4-prefix`), so non-string values no longer fail with `Unsupported type 'prefix:name'` (`type-checker.ts`, `imported_typedef.test.ts`).

## [0.1.4] — 2026-07-16

### Fixed

- **`augment` expansion:** when `expandUses` is true, merge `augment` children into target schema nodes (parity with Python `apply_augmentations`), including same-module, cross-file `import`, choice/`case`, and list targets; preserve shared `import_prefixes` across `expandUses` cloning so cross-module merges hit the parser cache (`augment-expand.ts`, `augment.test.ts`).

## [0.1.3] — 2026-07-16

### Changed

- **Dev dependencies:** bump `@types/node`, `esbuild`, and `vitest` to current releases; keep `typescript` on `^6.0.3` because `tsup` 8.5.1's bundled `rollup-plugin-dts` breaks `.d.ts` generation on TypeScript 7 ([tsup#1405](https://github.com/egoist/tsup/issues/1405)).
- **Integer built-in yang.json:** emit canonical JSON Schema `minimum` / `maximum` instead of `x-yang.builtin-type`; `parseJsonSchema` infers the YANG type from bounds (`integer-bounds.ts`, `tests/json/integer_builtin_bounds.test.ts`).
- **Unsupported-skip:** `rpc` and nested `input` / `output` under `rpc` are parsed; only top-level stray `input` / `output` and `action` remain skipped (`test/unsupported_skip.test.ts` updated).

### Fixed

- **Validator integer built-ins:** `TypeSystem` enforces RFC 7950 bounds for all int/uint built-ins (e.g. reject negative `uint32`); union members no longer accept arbitrary numbers via unknown-type fallback (`types.ts`).
- **Integer bounds round-trip:** resolve `min`/`max` when emitting bounds; infer `int32 { range "0..max"; }` and unconstrained `integer` correctly when parsing (`integer-bounds.ts`).
- **JSON default values:** coerce numeric leaf defaults on `$ref` typedefs to YANG string lexemes (`default-values.ts`).

### Added

- **Parser `rpc` / `input` / `output`:** module-level `rpc` with I/O blocks (`YangRpcStmt`, `YangInputStmt`, `YangOutputStmt` in `src/core/ast.ts`; `src/parser/statements/rpc.ts`); tests in `test/rpc_input_output.test.ts`.
- **Container substatement dispatch:** explicit data-node dispatch (parity with Python); `rpc` inside `container` is rejected.
- **JSON Schema `rpc`:** module-level RPCs under `x-yang.rpcs` with `input` / `output` blocks; round-trip via `parseJsonSchema` (`test/json/rpc_json.test.ts`). Integer built-ins round-trip via JSON Schema `minimum` / `maximum`.
- **GitHub Action `xyang-ts`:** reusable composite action and committed single-file CI artifact (`artifacts/xyang-ts.mjs`) for workflow consumers.

## [0.1.2] — 2026-05-19

First npm publish as **`@exergy-connect/xyang`** (renamed from `@xyang/ts`).

### Added

- **CLI `--anydata-validation` / `--anydata-module`:** `xyang-ts validate` supports `off` | `complete` | `candidate` and repeatable `--anydata-module` paths (parity with Python `xyang validate`); loads the host import closure plus extra modules, enables `ValidatorExtension.ANYDATA_VALIDATION`, and unwraps a single RFC 7951 qualified top-level key (`module:node` → `{ node: … }`). See `src/cli/args.ts`, `src/cli/load-anydata-modules.ts`, `test/cli-validate-args.test.ts`, `test/cli-validate-anydata.test.ts`.
- **`notification` parsing:** RFC 7950 §7.16 at module level and under `container`, `list`, `grouping`, and `augment` (`YangNotificationStmt`, `notification.ts`); removed from unsupported-skip.
- **CLI `--include-path`:** repeatable directory search for imported modules on `parse`, `validate`, and `convert` (same semantics as `parseYangFile(..., { includePath })` / `YangParser({ include_path })`).
- **Parser `reference`:** `reference` substatement on schema nodes (`YangStatement.reference`, `parse_reference`); revision bodies already stored `reference` on `module.revisions[]`.
- **Parser typedef `default`:** RFC 7950 §7.3 default values on typedefs (`YangTypedefStmt.default`, dedicated typedef body dispatch).
- **String concatenation:** `+` between quoted strings for `pattern`, `length`, `range`, and leafref `path` (`parse_string_concatenation`, `parse_string_argument`).
- **Implicit `choice` cases:** data nodes placed directly under `choice` become implicit `case` nodes (RFC 7950 §7.9.2).
- **XPath `parseXPathPath()`:** leafref paths parsed as paths only; multiple predicates on one step merge with `and` (leafref-style paths).
- **`metadata-substatements` helpers:** `withMetadataSubstatements` / `withDataNodeSubstatements` for shared `description`, `reference`, `config`, and `status` handlers.
- **Tests:** `test/parser_parity.test.ts` covering the above (typedef default, pattern concat, implicit choice, config storage, syntax error format, multi-predicate paths, include-path imports, leaf `reference`); `test/config.test.ts` for JSON Schema `x-yang.config`.

### Changed

- **npm package name:** `@xyang/ts` → **`@exergy-connect/xyang`** (scope matches the GitHub org; install with `npm install @exergy-connect/xyang`).
- **`augment` body parsing:** uses the same data-node substatement dispatch as Python (`choice` / `case`, `uses`, `notification`, `must`, `when`, prefixed extensions, etc.) instead of generic `parseStatement` (which rejected `case` under `augment`).
- **`config` substatement (RFC 7950 §7.21.1):** stored on data definition AST nodes and in JSON Schema `x-yang.config`; refine `config` applied on uses expansion.
- **JSON Schema defaults:** leaf `default` values emit as JSON literals (boolean/integer) and round-trip back to YANG string form (`default-values.ts`, Python parity).
- **Leafref / JSON:** `type` `path` and JSON-schema leafref validation use `parseXPathPath()` instead of the full XPath expression parser.
- **Module `typedefs` map:** includes `default` and `reference` when present on parsed typedefs.

### Fixed

- **`status` substatement (RFC 7950 §7.21.2):** consumed without storing on the AST in typedef and other metadata contexts (e.g. `ietf-interfaces` `interface-state-ref`); avoids parse failures on standard IETF modules.
- **`YangUsesStmt.augmentations`:** augment statements under `uses` attach to the uses node (parity with Python).
- **`uses` expansion:** apply `refine` `description` onto expanded targets (parity with Python).
- **`parse_config`:** narrow `current_parent` with `typeof … === "object"` before `"config" in parent` (TypeScript TS2638).
- **RFC 7950 quoted strings:** tokenizer decodes `\\`, `\"`, `\'`, `\n`, `\t`, and line continuation so double-quoted patterns (e.g. `ietf-yang-types` `date-and-time`) match RFC 3339 timestamps (`yang-strings.ts`, `test/yang-string-unescape.test.ts`).
- **`YangSyntaxError`:** `String(error)` / `toString()` returns `filename:line: message` when location is known (parity with Python).
- **Choice parsing:** inline `leaf` / `container` / … under `choice` no longer fall through to generic (invalid) statement handling.

## [0.1.0] — 2026-05-17

Initial TypeScript implementation (`xyang-ts` CLI); not published to npm under this version.

### Added

- YANG **1.1-shaped** parser and validator (subset; see root [FEATURES.md](../FEATURES.md)).
- **RFC 7950** built-in types and instance validation (including `union`, `leafref`, `identityref`, `instance-identifier`, `bits`, `binary`, etc.).
- Structural support: `module`, `grouping` / `uses` / `refine`, `augment`, `choice` / `case`, `must`, `when`, `if-feature`, and related constraints.
- **`xyang-ts`** CLI: `parse`, `validate`, `convert` (YANG → JSON Schema hybrid).
- JSON Schema export and **`parseJsonSchema`** round-trip where supported.
- XPath tokenizer, parser, and evaluator used by `must`, `when`, and leafref paths.
- Browser bundle (`dist/index.umd.min.global.js`) and Vitest suite under `test/`.

[Unreleased]: https://github.com/exergy-connect/xYang/compare/v1.0.14...HEAD
[1.0.14]: https://github.com/exergy-connect/xYang/compare/v1.0.13...v1.0.14
[1.0.13]: https://github.com/exergy-connect/xYang/compare/v1.0.12...v1.0.13
[1.0.12]: https://github.com/exergy-connect/xYang/compare/v1.0.11...v1.0.12
[1.0.11]: https://github.com/exergy-connect/xYang/compare/v1.0.10...v1.0.11
[1.0.10]: https://github.com/exergy-connect/xYang/compare/v1.0.9...v1.0.10
[1.0.9]: https://github.com/exergy-connect/xYang/compare/v1.0.8...v1.0.9
[1.0.8]: https://github.com/exergy-connect/xYang/compare/v1.0.7...v1.0.8
[1.0.7]: https://github.com/exergy-connect/xYang/compare/v1.0.6...v1.0.7
[1.0.6]: https://github.com/exergy-connect/xYang/compare/v1.0.5...v1.0.6
[1.0.5]: https://github.com/exergy-connect/xYang/compare/v1.0.4...v1.0.5
[1.0.4]: https://github.com/exergy-connect/xYang/compare/v1.0.3...v1.0.4
[1.0.3]: https://github.com/exergy-connect/xYang/compare/v1.0.2...v1.0.3
[1.0.2]: https://github.com/exergy-connect/xYang/compare/v1.0.1...v1.0.2
[1.0.1]: https://github.com/exergy-connect/xYang/compare/v1.0.0...v1.0.1
[1.0.0]: https://github.com/exergy-connect/xYang/compare/v0.1.11...v1.0.0
[0.1.11]: https://github.com/exergy-connect/xYang/compare/v0.1.10...v0.1.11
[0.1.10]: https://github.com/exergy-connect/xYang/compare/v0.1.9...v0.1.10
[0.1.9]: https://github.com/exergy-connect/xYang/compare/v0.1.8...v0.1.9
[0.1.8]: https://github.com/exergy-connect/xYang/compare/v0.1.7...v0.1.8
[0.1.7]: https://github.com/exergy-connect/xYang/compare/v0.1.6...v0.1.7
[0.1.6]: https://github.com/exergy-connect/xYang/compare/v0.1.5...v0.1.6
[0.1.5]: https://github.com/exergy-connect/xYang/compare/v0.1.4...v0.1.5
[0.1.4]: https://github.com/exergy-connect/xYang/compare/v0.1.3...v0.1.4
[0.1.3]: https://github.com/exergy-connect/xYang/compare/v0.1.2...v0.1.3
[0.1.2]: https://github.com/exergy-connect/xYang/compare/v0.1.1...v0.1.2
[0.1.0]: https://github.com/exergy-connect/xYang/tree/v0.1.0/ts
