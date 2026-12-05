# @exergy-connect/xyang

Parse YANG modules, validate RFC 7951 JSON instance data, and export JSON Schema without a NETCONF stack.

Requires Node.js 24 or newer. MIT licensed.

## Install

```bash
npm install @exergy-connect/xyang
```

## TypeScript / JavaScript API

```typescript
import { parseYangString, YangValidator } from "@exergy-connect/xyang";

const module = parseYangString(`
  module example {
    yang-version 1.1;
    namespace "urn:example";
    prefix ex;
    container settings {
      leaf name { type string; mandatory true; }
    }
  }
`);

const validator = new YangValidator(module);
const result = validator.validate({ settings: { name: "example" } });
console.log(result);
```

`validate()` returns `{ isValid, errors, warnings }`. Pass `{ nativeJson: true }` for native dict-style input (keyed objects for single-key lists, bare names, JSON numbers, `null` for empty). RFC 7951 is the default. Error paths point at the input as written.

Use `parseYangFile("path/to/module.yang")` to load a module from disk.

## Python ↔ TypeScript names

| Python | TypeScript |
| --- | --- |
| `parse_yang_file(path, include_path=...)` | `parseYangFile(path, { includePath })` |
| `YangParser(expand_uses=, include_path=)` | `new YangParser({ expandUses, includePath })` |
| `enable_extension` | `enableExtension` |
| `validate() -> (ok, errors, warnings)` | `validate() -> { isValid, errors, warnings }` |

`expand_uses`, `include_path`, `find_statement`, `get_all_leaves`, and `enable_extension` still work and warn once. Use the camelCase names.

## CLI

```bash
npx xyang-ts parse module.yang
npx xyang-ts validate module.yang data.json
npx xyang-ts convert module.yang
```

`validate --rpc NAME | --action PATH [--output] [--context data.json]` validates the data as that rpc's or action's input (default) or output: `{"module:input": {...}}`, or bare parameters with `--native-json`. `PATH` is the RFC 8040 §3.5.3 data resource identifier of the action node (`/ex:interfaces/interface=eth0/reset`). `--context` is server data (required for an action); it is validated first, its errors carry `"document": "context"`, and then `must` and `leafref` reach it from the operation node (RFC 7950 §6.4.1). In code: `validate(module, data, { rpc | action, direction, context })`.

`convert` prints JSON Schema to stdout. Add `--include-path DIR` for imported modules. `--native-json` selects native dict-style instance input; RFC 7951 JSON is the default. See the [project documentation](https://github.com/exergy-connect/xYang#readme) for additional flags and examples.

For a standalone executable without a Node.js install, use the Zig `xyang-zig` binary. Download and build instructions are in the [project README](https://github.com/exergy-connect/xYang#standalone-binary). Its flags match `xyang`; `convert` writes a `.yang.json` file (or `-o PATH`) rather than printing JSON Schema to stdout like `xyang-ts convert`.

### Generate configuration constants

`xyang validate`, `xyang-ts validate`, and `xyang-zig validate` can emit C, Zig, or Rust source after validating datastore input:

```bash
xyang validate model.yang instance.json --emit-config=zig --emit-path=config.zig
xyang-ts validate model.yang instance.json --emit-config=c --emit-path=config.h
xyang validate model.yang instance.json --emit-config=rust > config.rs
```

`--emit-path` defaults to stdout; `-` also selects stdout. Diagnostics go to stderr, and validation or generation failures leave an existing destination untouched. Generation includes schema defaults automatically: explicit values take precedence, typedef defaults are inherited, absent non-presence containers are traversed, and only the selected choice case contributes defaults. Absent presence containers and list entries are never created. Enabled features also apply to defaults. Empty leaf-lists use applicable schema defaults.

Zig output uses nested namespaces: import `config.zig` as `config` and access `config.server.port`. YANG names that require quoting remain exact, such as `config.server.@"max-connections"`. C and Rust use path-qualified names: `/server/port` becomes `config_server__port` in C and `CONFIG_SERVER__PORT` in Rust. Their punctuation becomes underscores; name collisions fail explicitly. Integer widths follow the resolved YANG type; booleans and `empty` become booleans. Strings, enumeration, identityref, bits, binary, and exact decimal64 values become string constants. Leaf-lists become typed arrays (C adds `__count`; an empty C array uses an excluded sentinel). Lists emit `count` and `item_0`, `item_1`, etc. within their Zig namespace; C/Rust join those path segments with `__`. Present presence containers emit a `present` marker.

This initial emitter rejects `when` conditions, union and leafref types, instance-identifiers, and populated anydata/anyxml nodes rather than dropping or guessing values. RPC/action emission is not supported. C output uses `static const` declarations; Zig and Rust output uses `pub const` declarations.

## Browser

```typescript
import { parseYangString, YangValidator } from "@exergy-connect/xyang/browser";
```

The browser entry point parses YANG source strings without filesystem access.

## Features and limitations

- Parse YANG modules, including imports, groupings, augments, and common constraints.
- Validate one consolidated JSON instance document, including types, cardinality, `must`, `when`, leafrefs, and identityrefs.
- Export JSON Schema 2020-12 with `x-yang` metadata.
- Optionally validate qualified JSON subtrees under `anydata`.

Unsupported YANG constructs may be skipped with a warning. `deviate not-supported` is applied; other `deviate` forms warn. XPath `contains`, `starts-with`, `substring`, `substring-before`, and `substring-after` are supported. See the [feature matrix and known gaps](https://github.com/exergy-connect/xYang/blob/main/FEATURES.md) and [RFC deviations](https://github.com/exergy-connect/xYang/blob/main/FEATURES.md#deviations-from-rfc-7950--rfc-7951).

[Source and documentation](https://github.com/exergy-connect/xYang) · [Report an issue](https://github.com/exergy-connect/xYang/issues)

## Infer required YANG features

For models gated by feature names or positive `and` conjunctions, infer the
minimum feature requirements from the elements present in an instance:

```typescript
import { parseYangString, inferRequiredFeatures } from "@exergy-connect/xyang";

const module = parseYangString(`module example {
  namespace "urn:example"; prefix ex;
  feature statistics;
  leaf count { if-feature "statistics"; type uint32; }
}`);
const features = inferRequiredFeatures(module, { "example:count": 3 });
// ["example:statistics"]
```

The result is a sorted, deduplicated list of `module-name:feature` strings (not
import prefixes). It includes gates on enclosing containers, lists, choices and
cases, gates carried by expanded uses/augments, and transitive feature
prerequisites. Absent nodes contribute nothing; an empty document returns `[]`.
Parse with uses expansion enabled (the default). Both unqualified members in the
current module and module-qualified members are accepted.

This API infers requirements from member presence; it does not validate values,
mandatory nodes, or other constraints. `anydata` and `anyxml` contents are opaque.
It throws for unknown or ambiguous instance members, unknown features, cyclic
prerequisites, malformed container/list structure, and encountered expressions
outside simple feature atoms or `and` conjunctions (`or`, `not`, and parentheses
are unsupported). Unsupported conditions on absent branches are not evaluated.
