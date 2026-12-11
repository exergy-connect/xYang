import { writeFileSync, renameSync, existsSync, unlinkSync } from "node:fs";
import { dirname, basename, join } from "node:path";
import { randomUUID } from "node:crypto";
/** Deterministic source constants from validated datastore instances. */
import { YangModule, YangStatement, type StatementTypeShape } from "./core/model";
import { ExactDecimal } from "./types";
import { iterInstance, projectInstance } from "./encoding";
import { resolveTypedef, TypeChecker } from "./validator/type-checker";
import { buildEnabledFeaturesMap, stmtIfFeaturesSatisfied } from "./validator/if-feature-eval";
import { modulePrefixResolver } from "./core/ast";
import { bindXPathPrefixes, parseXPath, xpathPrefixes } from "./xpath/parser";
import { XPathEvaluator, type XPathNode } from "./xpath/evaluator";

export type ConfigTarget = "c" | "zig" | "rust";
type Scalar = string | bigint | boolean;
type Constant = { path: string[]; kind: string; value: Scalar | Scalar[]; array: boolean };
const integer = /^(u?)int(8|16|32|64)$/;
const dataKinds = new Set(["container", "list", "leaf", "leaf-list", "anydata", "anyxml"]);

function typeInfo(module: YangModule, stmt: YangStatement): { kind: string; inherited: unknown } {
  let type = stmt.type;
  let inherited: unknown;
  const seen = new Set<StatementTypeShape>();
  while (type) {
    if (seen.has(type)) throw new Error(`cyclic config type: ${stmt.name}`);
    seen.add(type);
    const td = resolveTypedef(module, type);
    if (!td) return { kind: type.name, inherited };
    if (inherited === undefined) inherited = (td as typeof td & { default?: unknown }).default;
    type = td.type as StatementTypeShape | undefined;
  }
  throw new Error(`missing config type: ${stmt.name}`);
}

export function configConstants(module: YangModule, data: unknown, options: {
  nativeJson?: boolean; features?: Record<string, ReadonlySet<string>>
} = {}): Constant[] {
  const projected = projectInstance([...iterInstance(data, module, { nativeJson: options.nativeJson })], module.name ?? "").data;
  const enabled = buildEnabledFeaturesMap(module, options.features);
  const checker = new TypeChecker(module, { enabledByModule: enabled });
  const out: Constant[] = [];
  const rootNode: XPathNode = { data: projected, schema: module, parent: null };
  const evaluator = new XPathEvaluator();
  const whenActive = (stmt: YangStatement, parentNode: XPathNode, currentNode: XPathNode, here: string[], present: boolean): boolean => {
    if (!stmt.when) return true;
    const when = stmt.when as Record<string, unknown>;
    const expression = typeof when.expression === "string" ? when.expression : "";
    try {
      const ast = parseXPath(expression);
      const recorded = when.xpath_prefixes as Record<string, string> | undefined;
      if (xpathPrefixes(ast).size) bindXPathPrefixes(ast, recorded ? prefix => recorded[prefix] : modulePrefixResolver(module), expression);
      const node = when.evaluate_with_parent_context === true ? parentNode : currentNode;
      const result = evaluator.eval(ast, { current: node, root: rootNode }, node);
      const allowed = Array.isArray(result) ? result.length > 0 : typeof result === "boolean" ? result : typeof result === "number" ? result !== 0 && !Number.isNaN(result) : typeof result === "string" ? result.length > 0 : result != null;
      if (!allowed && present) throw new Error(`/${here.join("/")}: node is not allowed by when condition`);
      return allowed;
    } catch (error) {
      if (error instanceof Error && error.message.includes("node is not allowed")) throw error;
      throw new Error(`/${here.join("/")}: error evaluating when expression`);
    }
  };
  const active = (stmt: YangStatement): boolean => stmtIfFeaturesSatisfied(stmt.if_features, module, enabled, stmt.included_from);
  const owner = (stmt: YangStatement, parent: string): string => stmt.defining_module || parent;
  const member = (obj: Record<string, unknown>, stmt: YangStatement, parent: string): string | undefined => {
    const name = stmt.name ?? "";
    const mod = owner(stmt, parent);
    return [mod === parent ? name : `${mod}:${name}`, `${mod}:${name}`].find(k => Object.hasOwn(obj, k));
  };
  function children(schema: { statements: YangStatement[] }, obj: Record<string, unknown>, parent: string, parentNode: XPathNode, path: string[]): YangStatement[] {
    const result: YangStatement[] = [];
    for (const stmt of schema.statements) {
      if (!active(stmt)) continue;
      if (stmt.keyword === "choice") {
        const cases = stmt.statements;
        let selected = cases.filter(c => children(c, obj, parent, parentNode, path).some(child => member(obj, child, parent) !== undefined));
        if (stmt.when && !whenActive(stmt, parentNode, parentNode, [...path, stmt.name ?? "choice"], selected.length > 0)) continue;
        if (!selected.length) selected = cases.filter(c => c.name === stmt.default);
        for (const c of selected) {
          const hasData = children(c, obj, parent, parentNode, path).some(child => member(obj, child, parent) !== undefined);
          if (active(c) && whenActive(c, parentNode, parentNode, [...path, c.name ?? "case"], hasData)) result.push(...children(c, obj, parent, parentNode, path));
        }
      } else if (stmt.keyword === "case") result.push(...children(stmt, obj, parent, parentNode, path));
      else if (dataKinds.has(stmt.keyword ?? "")) result.push(stmt);
    }
    return result;
  }
  function walk(schema: { statements: YangStatement[] }, obj: Record<string, unknown>, path: string[], parent: string, parentNode: XPathNode): void {
    const statements = children(schema, obj, parent, parentNode, path);
    const recognized = new Set(statements.map(stmt => member(obj, stmt, parent)));
    const unknown = Object.keys(obj).filter(key => !recognized.has(key));
    if (unknown.length) throw new Error(`/${path.join("/")}: unsupported config members: ${unknown.sort().join(", ")}`);
    for (const stmt of statements) {
      const mod = owner(stmt, parent);
      const here = [...path, mod === parent ? stmt.name! : `${mod}:${stmt.name}`];
      const key = member(obj, stmt, parent);
      let value = key === undefined ? undefined : obj[key];
      const currentNode: XPathNode = { data: value, schema: stmt, parent: parentNode };
      if (stmt.keyword === "list" && key !== undefined) {
        for (const entry of value as Record<string, unknown>[])
          whenActive(stmt, parentNode, { data: entry, schema: stmt, parent: parentNode }, here, true);
      } else if (!whenActive(stmt, parentNode, currentNode, here, key !== undefined)) continue;
      if (stmt.keyword === "container") {
        if (key !== undefined && stmt.presence !== undefined) out.push({ path: [...here, "present"], kind: "boolean", value: true, array: false });
        if (key !== undefined || stmt.presence === undefined) walk(stmt, (value ?? {}) as Record<string, unknown>, here, mod, currentNode);
        continue;
      }
      if (stmt.keyword === "list") {
        if (key !== undefined) {
          const entries = value as Record<string, unknown>[];
          out.push({ path: [...here, "count"], kind: "uint64", value: BigInt(entries.length), array: false });
          entries.forEach((entry, i) => walk(stmt, entry, [...here, `item_${i}`], mod, { data: entry, schema: stmt, parent: parentNode }));
        }
        continue;
      }
      if (stmt.keyword === "anydata" || stmt.keyword === "anyxml") {
        if (key !== undefined) throw new Error(`/${here.join("/")}: unsupported config node`);
        continue;
      }
      const { kind, inherited } = typeInfo(module, stmt);
      const array = stmt.keyword === "leaf-list";
      let fromDefault = false;
      if (key === undefined || (array && !(value as unknown[]).length)) {
        const defaults = array ? (stmt.defaults?.length ? stmt.defaults : inherited !== undefined ? [inherited] : []) : (stmt.default ?? inherited);
        if (defaults !== undefined && defaults !== null && (!array || ((defaults as unknown[]).length && (stmt.min_elements ?? 0) === 0))) { value = defaults; fromDefault = true; }
        else if (key === undefined) continue;
      }
      if (!integer.test(kind) && !["boolean", "string", "enumeration", "identityref", "bits", "binary", "decimal64", "empty"].includes(kind)) {
        throw new Error(`/${here.join("/")}: unsupported config type ${kind}`);
      }
      const decode = (v: unknown): Scalar => {
        if (integer.test(kind)) {
          if (typeof v === "number" && !Number.isSafeInteger(v)) throw new Error(`/${here.join("/")}: unsafe integer config value`);
          return BigInt(v as string | bigint | number);
        }
        if (kind === "boolean") {
          if (![true, false, "true", "false"].includes(v as boolean | string)) throw new Error(`/${here.join("/")}: invalid boolean default`);
          return v === true || v === "true";
        }
        if (kind === "empty") return true;
        return v instanceof ExactDecimal ? v.text : String(v);
      };
      const decoded = array ? (value as unknown[]).map(decode) : decode(value);
      if (fromDefault) {
        for (const item of array ? decoded as Scalar[] : [decoded as Scalar]) {
          const checked = kind === "decimal64" ? new ExactDecimal(item as string) :
            integer.test(kind) && !kind.endsWith("64") ? Number(item) : item;
          const issues = checker.validate(checked, stmt.type!.name, stmt.type);
          if (issues.length) throw new Error(`/${here.join("/")}: invalid schema default: ${JSON.stringify(issues)}`);
        }
      }
      out.push({ path: here, kind, value: decoded, array });
    }
  }
  walk(module, projected as Record<string, unknown>, [], module.name ?? "", rootNode);
  return out;
}

function stringLiteral(value: string, target: ConfigTarget): string {
  if (Buffer.from(value, "utf8").toString("utf8") !== value) throw new Error("config string contains an unpaired Unicode surrogate");
  if (target === "rust") return '"' + [...value].map(c => {
    const n = c.codePointAt(0)!;
    return n >= 32 && n < 127 && c !== '"' && c !== "\\" ? c : `\\u{${n.toString(16)}}`;
  }).join("") + '"';
  return '"' + [...Buffer.from(value, "utf8")].map(b => {
    if (b >= 32 && b < 127 && ![34, 92, 63].includes(b)) return String.fromCharCode(b);
    return target === "c" ? `\\${b.toString(8).padStart(3, "0")}` : `\\x${b.toString(16).padStart(2, "0")}`;
  }).join("") + '"';
}

const zigKeywords = new Set(`addrspace align allowzero and anyframe anytype asm break callconv catch
comptime const continue defer else enum errdefer error export extern fn for if inline noalias
noinline nosuspend opaque or orelse packed pub resume return linksection struct suspend switch
test threadlocal try union unreachable var volatile while anyerror anyopaque bool c_int c_long c_longdouble c_longlong c_char c_short c_uint c_ulong c_ulonglong c_ushort comptime_float comptime_int f128 f16 f32 f64 f80 false isize noreturn null true type undefined usize void`.split(/\s+/));
type Branch = Map<string, Branch | Constant>;
function zigConfig(constants: Constant[]): string {
  const root: Branch = new Map();
  for (const item of constants) {
    let branch = root;
    for (const segment of item.path.slice(0, -1)) {
      if (!branch.has(segment)) branch.set(segment, new Map());
      const child = branch.get(segment)!;
      if (!(child instanceof Map)) throw new Error(`/${item.path.join("/")}: generated identifier collision`);
      branch = child;
    }
    const name = item.path.at(-1)!;
    if (branch.has(name)) throw new Error(`/${item.path.join("/")}: generated identifier collision`);
    branch.set(name, item);
  }
  const lines = ["// Generated by xYang. Do not edit."];
  function render(branch: Branch, depth: number): void {
    const indent = "    ".repeat(depth);
    for (const [name, item] of branch) {
      const identifier = /^[A-Za-z_][A-Za-z0-9_]*$/.test(name) && name !== "_" && !/^[iu][0-9]+$/.test(name) && !zigKeywords.has(name) ? name : "@" + stringLiteral(name, "zig");
      if (item instanceof Map) {
        lines.push(`${indent}pub const ${identifier} = struct {`);
        render(item, depth + 1);
        lines.push(`${indent}};`);
        continue;
      }
      const match = integer.exec(item.kind);
      let type = match ? `${match[1] ? "u" : "i"}${match[2]}` : ["boolean", "empty"].includes(item.kind) ? "bool" : "[]const u8";
      const literal = (v: Scalar): string => match ? String(v) : type === "bool" ? (v ? "true" : "false") : stringLiteral(v as string, "zig");
      let value: string;
      if (item.array) {
        const values = (item.value as Scalar[]).map(literal);
        type = `[${values.length}]${type}`;
        value = `.{ ${values.join(", ")} }`;
      } else value = literal(item.value as Scalar);
      lines.push(`${indent}pub const ${identifier}: ${type} = ${value};`);
    }
  }
  render(root, 0);
  return lines.join("\n") + "\n";
}

export function emitConfig(module: YangModule, data: unknown, target: ConfigTarget, options: Parameters<typeof configConstants>[2] = {}): string {
  const constants = configConstants(module, data, options);
  if (target === "zig") return zigConfig(constants);
  const lines = ["// Generated by xYang. Do not edit."];
  if (target === "c") lines.push("#pragma once", "#include <stdbool.h>", "#include <stdint.h>", "#include <stddef.h>");
  const used = new Set<string>();
  for (const item of constants) {
    let name = "config_" + item.path.map(s => s.replace(/[^A-Za-z0-9_]/g, "_")).join("__");
    if (target === "rust") name = name.toUpperCase();
    if (used.has(name)) throw new Error(`/${item.path.join("/")}: generated identifier collision: ${name}`);
    used.add(name);
    const match = integer.exec(item.kind);
    let type: string;
    let literal: (v: Scalar) => string;
    if (match) {
      const [, unsigned, width] = match;
      type = target === "c" ? `${unsigned}int${width}_t` : `${unsigned ? "u" : "i"}${width}`;
      literal = v => {
        const n = v as bigint;
        if (target !== "c") return String(n);
        const macro = `${unsigned ? "U" : ""}INT${width}_C`;
        return n < 0n ? `(-${macro}(${-(n + 1n)}) - 1)` : `${macro}(${n})`;
      };
    } else if (item.kind === "boolean" || item.kind === "empty") {
      type = "bool";
      literal = v => v ? "true" : "false";
    } else {
      type = { c: "char *const", zig: "[]const u8", rust: "&str" }[target];
      literal = v => stringLiteral(v as string, target);
    }
    const values = item.array ? (item.value as Scalar[]).map(literal) : [];
    if (target === "c") {
      if (item.array) {
        lines.push(`static const ${type} ${name}[${Math.max(1, values.length)}] = { ${values.length ? values.join(", ") : "0"} };`);
        const countName = name + "__count";
        if (used.has(countName)) throw new Error(`generated identifier collision: ${countName}`);
        used.add(countName);
        lines.push(`static const size_t ${countName} = ${values.length};`);
      } else lines.push(`static const ${type} ${name} = ${literal(item.value as Scalar)};`);
    } else {
      lines.push(`pub const ${name}: ${item.array ? `[${type}; ${values.length}]` : type} = ${item.array ? `[${values.join(", ")}]` : literal(item.value as Scalar)};`);
    }
  }
  return lines.join("\n") + "\n";
}

/** Replace the destination only after generation succeeds. */
export function writeConfig(source: string, destination?: string): void {
  if (destination === undefined || destination === "-") {
    process.stdout.write(source);
    return;
  }
  const temporary = join(dirname(destination), `.${basename(destination)}.${randomUUID()}`);
  try {
    writeFileSync(temporary, source, { encoding: "utf8", flag: "wx" });
    renameSync(temporary, destination);
  } finally {
    if (existsSync(temporary)) unlinkSync(temporary);
  }
}
