import { XPathEvaluationError } from "../core/errors";
import { YangModule } from "../core/model";
import { isDerivedFromOrSelfQNames, isDerivedFromStrictQNames } from "../identity-graph";
import { XPathAstNode, XPathBinaryNode, XPathPathNode, XPathPathSegment, isWildcardStep, pathCacheKey, stepPrefix } from "./ast";
import { unknownFunctionError } from "./functions";

export type XPathSchema = {
  keyword?: string;
  name?: string;
  default?: unknown;
  type?: { name?: string; path?: unknown; [key: string]: unknown };
  statements?: XPathSchema[];
};

export type XPathNode = {
  data: unknown;
  schema: XPathSchema | null;
  parent: XPathNode | null;
};

/** One cached node-set, and the leafref value set derived from it on first use. */
export type XPathPathCacheEntry = {
  nodes: XPathNode[];
  values?: ReadonlySet<unknown>;
};

/** Per-validation cache of absolute cacheable paths, keyed by `pathCacheKey`; one per root node. */
export type XPathPathCache = Map<string, XPathPathCacheEntry>;

export type XPathContext = {
  current: XPathNode;
  root: XPathNode;
  /** Shared by every expression of one validation run; omitted disables caching. */
  pathCache?: XPathPathCache;
};

export type XPathCacheStats = { lookups: number; hits: number; hitRatio: number };

/** Scalar target values, for exact leafref membership: the string "1" is not the number 1. */
function targetValues(nodes: XPathNode[]): Set<unknown> {
  const values = new Set<unknown>();
  for (const node of nodes) {
    const v = node.data;
    if (typeof v === "string" || typeof v === "number" || typeof v === "boolean") {
      values.add(v);
    }
  }
  return values;
}

function isNode(value: unknown): value is XPathNode {
  return Boolean(value) && typeof value === "object" && "schema" in (value as Record<string, unknown>) && "parent" in (value as Record<string, unknown>);
}

function isNodeSet(value: unknown): value is XPathNode[] {
  return Array.isArray(value) && (value.length === 0 || isNode(value[0]));
}

function toYangBool(value: unknown): boolean {
  if (Array.isArray(value)) {
    return value.length > 0;
  }
  if (typeof value === "boolean") {
    return value;
  }
  if (typeof value === "number") {
    return value !== 0 && !Number.isNaN(value);
  }
  if (typeof value === "string") {
    return value !== "";
  }
  return value !== null && value !== undefined;
}

function nodeSetValues(value: unknown): unknown[] {
  if (Array.isArray(value)) {
    return value.map((item) => (isNode(item) ? item.data : item));
  }
  if (isNode(value)) {
    return [value.data];
  }
  if (value === undefined || value === null) {
    return [];
  }
  return [value];
}

function firstValue(value: unknown): unknown {
  const values = nodeSetValues(value);
  return values[0];
}

/** XPath 1.0 string conversion, the same as `string()` for one argument. */
function asXPathString(value: unknown): string {
  const first = firstValue(value);
  return first == null ? "" : String(first);
}

/** Wrong arity is an evaluation error. Validators report it as `xpath-error`. */
function requireArity(name: string, args: XPathAstNode[], expected: number): void {
  if (args.length !== expected) {
    throw new XPathEvaluationError(`${name}() expects ${expected} arguments, got ${args.length}`);
  }
}

/** XPath 1.0 number conversion, the same as `number()` for one argument. */
function asXPathNumber(value: unknown): number {
  const first = firstValue(value);
  const numberValue = Number(first);
  return Number.isNaN(numberValue) ? Number.NaN : numberValue;
}

/** XPath 1.0 `round`: half toward +∞. NaN and infinities are unchanged. */
function xpathRound(value: number): number {
  if (!Number.isFinite(value)) {
    return value;
  }
  if (value === 0) {
    return value;
  }
  if (value >= -0.5 && value < 0) {
    return -0;
  }
  return Math.floor(value + 0.5);
}

/** 0-based index of a 1-based position boundary, clamped to `[0, length]`. */
function substringOffset(boundary: number, length: number): number {
  if (!(boundary > 1)) {
    return 0;
  }
  const index = boundary - 1;
  if (!(index < length)) {
    return length;
  }
  return Math.trunc(index);
}

/** Characters whose 1-based position `p` satisfies `start <= p < end` (IEEE). */
function substringOf(source: string, start: number, end: number): string {
  if (Number.isNaN(start) || Number.isNaN(end) || start === Number.POSITIVE_INFINITY || end === Number.NEGATIVE_INFINITY) {
    return "";
  }
  const length = source.length;
  const lo = substringOffset(start, length);
  const hi = end === Number.POSITIVE_INFINITY ? length : substringOffset(end, length);
  if (lo >= hi) {
    return "";
  }
  return source.slice(lo, hi);
}

function coercePair(left: unknown, right: unknown): [unknown, unknown] {
  if (typeof left === "boolean" || typeof right === "boolean") {
    return [toYangBool(left), toYangBool(right)];
  }
  if (typeof left === "number" && typeof right === "number") {
    return [left, right];
  }
  const leftNum = Number(left);
  const rightNum = Number(right);
  if (!Number.isNaN(leftNum) && !Number.isNaN(rightNum)) {
    return [leftNum, rightNum];
  }
  return [String(left ?? "").trim(), String(right ?? "").trim()];
}

function compareEq(left: unknown, right: unknown): boolean {
  const leftValues = nodeSetValues(left);
  const rightValues = Array.isArray(right) && !isNodeSet(right) ? right : nodeSetValues(right);
  if (leftValues.length === 0 || rightValues.length === 0) {
    return leftValues.length === 0 && rightValues.length === 0;
  }
  const leftIsNode = isNodeSet(left) || isNode(left);
  const rightIsNode = isNodeSet(right) || isNode(right);
  for (const leftValue of leftValues) {
    for (const rightValue of rightValues) {
      if (leftValue == null && rightValue == null) {
        return true;
      }
      if (leftValue == null || rightValue == null) {
        continue;
      }
      // A boolean leaf has a canonical string value for XPath string comparisons.
      if (leftIsNode && typeof leftValue === "boolean" && typeof rightValue === "string") {
        if (String(leftValue) === rightValue) return true;
        continue;
      }
      if (rightIsNode && typeof rightValue === "boolean" && typeof leftValue === "string") {
        if (leftValue === String(rightValue)) return true;
        continue;
      }
      const [cl, cr] = coercePair(leftValue, rightValue);
      if (cl === cr) {
        return true;
      }
    }
  }
  return false;
}

function compareOrdered(left: unknown, right: unknown, op: "<" | ">"): boolean {
  const before = (a: number | string, b: number | string): boolean => (op === "<" ? a < b : a > b);
  for (const leftValue of nodeSetValues(left)) {
    for (const rightValue of nodeSetValues(right)) {
      const [cl, cr] = coercePair(leftValue, rightValue);
      if (typeof cl === "number" && typeof cr === "number") {
        if (before(cl, cr)) {
          return true;
        }
        continue;
      }
      if (before(`${cl}`, `${cr}`)) {
        return true;
      }
    }
  }
  return false;
}

/** List / leaf-list instance arrays step through each entry; other nodes return null. */
function expandEntries(node: XPathNode, step: (entry: XPathNode) => XPathNode[]): XPathNode[] | null {
  const schema = node.schema;
  if (!Array.isArray(node.data) || (schema?.keyword !== "list" && schema?.keyword !== "leaf-list")) {
    return null;
  }
  const expanded: XPathNode[] = [];
  for (const item of node.data) {
    expanded.push(...step({ data: item, schema, parent: node }));
  }
  return expanded;
}

function getSchemaChildren(schema: XPathSchema | null): XPathSchema[] {
  if (!schema || !Array.isArray(schema.statements)) {
    return [];
  }
  return schema.statements;
}

function findSchemaChild(schema: XPathSchema | null, name: string): XPathSchema | null {
  for (const child of getSchemaChildren(schema)) {
    if (child?.name === name) {
      return child;
    }
  }
  return null;
}

const WILDCARD_DATA_KEYWORDS = new Set(["container", "list", "leaf", "leaf-list", "anydata", "anyxml"]);

function dataChildren(schema: XPathSchema | null, out: XPathSchema[] = []): XPathSchema[] {
  for (const child of getSchemaChildren(schema)) {
    if (child.keyword === "choice" || child.keyword === "case") {
      dataChildren(child, out);
    } else if (WILDCARD_DATA_KEYWORDS.has(child.keyword ?? "")) {
      out.push(child);
    }
  }
  return out;
}

/** `*` / `prefix:*`: every data-node child present in the instance (or by default). With `module`, only that module's children. */
function stepWildcard(node: XPathNode, context: XPathContext, module: string | undefined): XPathNode[] {
  const data = node.data;
  const schema = node.schema;

  const entries = expandEntries(node, (entry) => stepWildcard(entry, context, module));
  if (entries) {
    return entries;
  }
  if (!data || typeof data !== "object") {
    return [];
  }

  const record = data as Record<string, unknown>;
  const rootModule = (context.root.schema as { name?: string } | null)?.name ?? "";
  const parentModule = nodeModule(node, rootModule);
  const result: XPathNode[] = [];
  for (const child of dataChildren(schema)) {
    const definedIn = definingModule(child, rootModule);
    if (module !== undefined && definedIn !== module) {
      continue;
    }
    const key = memberName(child, parentModule);
    let value: unknown;
    if (Object.prototype.hasOwnProperty.call(record, key)) {
      value = record[key];
      if (value === null) {
        value = true;
      }
    } else {
      value = defaultValue(child);
    }
    if (value === undefined) {
      continue;
    }
    if (child.keyword === "list" || child.keyword === "leaf-list") {
      const items = Array.isArray(value) ? value : [value];
      for (const item of items) {
        result.push({ data: item, schema: child, parent: node });
      }
    } else {
      result.push({ data: value, schema: child, parent: node });
    }
  }
  return result;
}

function defaultValue(schema: XPathSchema | null): unknown {
  if (!schema || schema.keyword !== "leaf") {
    return undefined;
  }
  const raw = schema.default;
  const typeName = (schema.type as Record<string, unknown> | undefined)?.name;
  if (typeName === "boolean" && typeof raw === "string") {
    const lower = raw.toLowerCase();
    if (lower === "true") return true;
    if (lower === "false") return false;
  }
  return raw;
}

function definingModule(child: XPathSchema, parentModule: string): string {
  const explicit = (child as { defining_module?: string }).defining_module;
  return typeof explicit === "string" && explicit.length > 0 ? explicit : parentModule;
}

/**
 * Module that names `node`'s children in the canonical tree (RFC 7951 §4).
 * An augmented node belongs to the augmenting module; otherwise it belongs to its parent.
 */
function nodeModule(node: XPathNode, rootModule: string): string {
  const explicit = (node.schema as { defining_module?: string } | null)?.defining_module;
  if (typeof explicit === "string" && explicit.length > 0) return explicit;
  if (node.parent) return nodeModule(node.parent, rootModule);
  return rootModule;
}

/** RFC 7951 member name of `child` under a parent data node in `parentModule`. */
function memberName(child: XPathSchema, parentModule: string): string {
  const local = child.name ?? "";
  const owner = definingModule(child, parentModule);
  return !parentModule || owner === parentModule ? local : `${owner}:${local}`;
}

/**
 * Step to the child a named segment selects. An unprefixed step matches the local name. A
 * `prefix:name` step matches only a child that module defines (`segment.module`, bound when the
 * module was loaded); an unbound prefix, as in an RFC 7951 `instance-identifier`, is a module name
 * (RFC 7951 §6.11).
 */
function stepNamed(node: XPathNode, segment: XPathPathSegment, rootModule: string): XPathNode[] {
  const prefix = stepPrefix(segment.step);
  if (prefix === undefined) {
    return stepNode(node, segment.step, rootModule);
  }
  const data = node.data;
  const schema = node.schema;
  if (Array.isArray(data) && (schema?.keyword === "list" || schema?.keyword === "leaf-list")) {
    return data.flatMap((item) => stepNamed({ data: item, schema, parent: node }, segment, rootModule));
  }
  const module = segment.module ?? prefix;
  const local = segment.step.slice(prefix.length + 1);
  const child = dataChildren(schema).find((c) => c.name === local && definingModule(c, rootModule) === module);
  if (!child) {
    return [];
  }
  return stepChild(node, memberName(child, nodeModule(node, rootModule)), child);
}

function stepNode(node: XPathNode, step: string, rootModule: string): XPathNode[] {
  const entries = expandEntries(node, (entry) => stepNode(entry, step, rootModule));
  if (entries) {
    return entries;
  }

  const childSchema = findSchemaChild(node.schema, step);
  return stepChild(node, childSchema ? memberName(childSchema, nodeModule(node, rootModule)) : step, childSchema);
}

function stepChild(node: XPathNode, step: string, childSchema: XPathSchema | null): XPathNode[] {
  const data = node.data;

  let value: unknown;
  if (data && typeof data === "object" && !Array.isArray(data)) {
    const asRecord = data as Record<string, unknown>;
    if (step in asRecord) {
      value = asRecord[step];
      if (value === null) {
        value = true;
      }
    } else {
      value = defaultValue(childSchema);
    }
  }

  if (value === undefined) {
    return [];
  }

  if (childSchema?.keyword === "list" || childSchema?.keyword === "leaf-list") {
    if (Array.isArray(value)) {
      return value.map((item) => ({ data: item, schema: childSchema, parent: node }));
    }
    return [{ data: value, schema: childSchema, parent: node }];
  }

  return [{ data: value, schema: childSchema, parent: node }];
}

export class XPathEvaluator {
  eval(ast: XPathAstNode, context: XPathContext, node: XPathNode): unknown {
    switch (ast.kind) {
      case "literal":
        return ast.value;
      case "path":
        return this.evalPath(ast, context, node);
      case "binary":
        return this.evalBinary(ast, context, node);
      case "function":
        return this.evalFunction(ast.name, ast.args, context, node);
      default:
        return null;
    }
  }

  private cacheLookups = 0;

  private cacheHits = 0;

  /** Reset cache stats. Call at the start of each validation run. */
  clearCacheStats(): void {
    this.cacheLookups = 0;
    this.cacheHits = 0;
  }

  getCacheStats(): XPathCacheStats {
    return {
      lookups: this.cacheLookups,
      hits: this.cacheHits,
      hitRatio: this.cacheLookups ? this.cacheHits / this.cacheLookups : 0
    };
  }

  /**
   * Resolve a path expression to a node-set. Only absolute cacheable paths (`path.isCacheable`)
   * use `context.pathCache`; every other path is evaluated from `node` each time.
   */
  evalPath(path: XPathPathNode, context: XPathContext, node: XPathNode): XPathNode[] {
    const entry = this.cacheEntry(path, context, node);
    return entry ? entry.nodes : this.evalPathUncached(path, context, node);
  }

  /** Leafref target values of `path`; a cached path builds its set once per validation run. */
  evalPathValues(path: XPathPathNode, context: XPathContext, node: XPathNode): ReadonlySet<unknown> {
    const entry = this.cacheEntry(path, context, node);
    if (!entry) {
      return targetValues(this.evalPathUncached(path, context, node));
    }
    entry.values ??= targetValues(entry.nodes);
    return entry.values;
  }

  private cacheEntry(path: XPathPathNode, context: XPathContext, node: XPathNode): XPathPathCacheEntry | undefined {
    const cache = context.pathCache;
    if (!cache || path.isCacheable !== true) {
      return undefined;
    }
    this.cacheLookups += 1;
    const key = pathCacheKey(path);
    let entry = cache.get(key);
    if (entry) {
      this.cacheHits += 1;
      return entry;
    }
    entry = { nodes: this.evalPathUncached(path, context, node) };
    cache.set(key, entry);
    return entry;
  }

  private evalPathUncached(path: XPathPathNode, context: XPathContext, node: XPathNode): XPathNode[] {
    return this.evalSegments(path, context, [path.isAbsolute ? context.root : node]);
  }

  private evalSegments(path: XPathPathNode, context: XPathContext, nodes: XPathNode[]): XPathNode[] {
    for (let i = 0; i < path.segments.length; i += 1) {
      const segment = path.segments[i];
      if (!segment.step) {
        nodes = this.stepDescendant(nodes, context, path.segments[++i]);
        continue;
      }
      if (segment.step === ".") {
        // keep current nodes
      } else if (segment.step === "..") {
        nodes = nodes.map((entry) => entry.parent).filter((entry): entry is XPathNode => Boolean(entry));
      } else if (isWildcardStep(segment.step)) {
        if (segment.step !== "*" && segment.module === undefined) {
          throw new XPathEvaluationError(`Prefix of '${segment.step}' is not bound to a module`);
        }
        const next: XPathNode[] = [];
        for (const entry of nodes) {
          next.push(...stepWildcard(entry, context, segment.module));
        }
        nodes = next;
      } else {
        const next: XPathNode[] = [];
        const rootModule = (context.root.schema as { name?: string } | null)?.name ?? "";
        for (const entry of nodes) {
          next.push(...stepNamed(entry, segment, rootModule));
        }
        nodes = next;
      }

      if (segment.predicate) {
        nodes = this.applyPredicate(nodes, segment.predicate, context);
      }
    }

    return nodes;
  }

  private applyPredicate(nodes: XPathNode[], predicate: XPathAstNode, context: XPathContext): XPathNode[] {
    return nodes.filter((candidate, index) => {
      const value = this.eval(predicate, context, candidate);
      return typeof value === "number" && Number.isFinite(value)
        ? Math.trunc(value) === index + 1
        : toYangBool(value);
    });
  }

  private stepDescendant(nodes: XPathNode[], context: XPathContext, segment: XPathPathSegment): XPathNode[] {
    const rootModule = (context.root.schema as { name?: string } | null)?.name ?? "";
    // Child steps can wrap the same object in distinct cursors.
    const rootKey = (node: XPathNode): object => node.data !== null &&
      typeof node.data === "object" && !Array.isArray(node.data) ? node.data : node;
    const roots = new Map(nodes.map(node => [rootKey(node), node]));
    const result = new Set<XPathNode>();
    const prefix = stepPrefix(segment.step);
    const owner = segment.module ?? prefix;
    if (isWildcardStep(segment.step) && segment.step !== "*" && segment.module === undefined) {
      throw new XPathEvaluationError(`Prefix of '${segment.step}' is not bound to a module`);
    }
    const filtered = (candidates: XPathNode[]) => segment.predicate
      ? this.applyPredicate(candidates, segment.predicate, context)
      : candidates;
    const visit = (node: XPathNode): void => {
      const children = stepWildcard(node, context, undefined);
      let selected = new Set<XPathNode>();
      if (segment.step === "." || segment.step === "..") {
        const candidate = segment.step === "." ? node : node.parent;
        if (candidate && filtered([candidate]).length > 0) result.add(candidate);
      } else {
        let matches: XPathNode[];
        if (isWildcardStep(segment.step)) {
          matches = children.filter(child => owner === undefined ||
            (child.schema !== null && definingModule(child.schema, rootModule) === owner));
        } else {
          const schema = prefix === undefined
            ? findSchemaChild(node.schema, segment.step)
            : dataChildren(node.schema).find(child => child.name === segment.step.slice(prefix.length + 1) &&
              definingModule(child, rootModule) === owner);
          matches = children.filter(child => child.schema === schema);
        }
        // A predicate such as //entry[1] is evaluated for each parent.
        selected = new Set(filtered(matches));
      }
      for (const child of children) {
        if (selected.has(child)) result.add(child);
        visit(child);
      }
    };
    for (const node of roots.values()) {
      let parent = node.parent;
      while (parent && !roots.has(rootKey(parent))) parent = parent.parent;
      if (!parent) visit(node);
    }
    return [...result];
  }

  private evalBinary(ast: XPathBinaryNode, context: XPathContext, node: XPathNode): unknown {
    const op = ast.operator;

    if (op === "or") {
      const left = this.eval(ast.left, context, node);
      if (toYangBool(left)) {
        return true;
      }
      return toYangBool(this.eval(ast.right, context, node));
    }

    if (op === "and") {
      const left = this.eval(ast.left, context, node);
      if (!toYangBool(left)) {
        return false;
      }
      return toYangBool(this.eval(ast.right, context, node));
    }

    if (op === "/") {
      const left = this.eval(ast.left, context, node);
      const leftNodes = isNodeSet(left) ? left : isNode(left) ? [left] : [];
      if (ast.right.kind === "path" && ast.right.segments[0]?.step === "") {
        return this.evalSegments(ast.right, context, leftNodes);
      }
      const results: XPathNode[] = [];
      for (const leftNode of leftNodes) {
        const right = this.eval(ast.right, context, leftNode);
        if (isNodeSet(right)) {
          results.push(...right);
        } else if (isNode(right)) {
          results.push(right);
        }
      }
      return results;
    }

    const left = this.eval(ast.left, context, node);
    const right = this.eval(ast.right, context, node);

    if (op === "=") {
      return compareEq(left, right);
    }
    if (op === "!=") {
      return !compareEq(left, right);
    }
    if (op === "<") {
      return compareOrdered(left, right, "<");
    }
    if (op === ">") {
      return compareOrdered(left, right, ">");
    }
    if (op === "<=") {
      return compareEq(left, right) || compareOrdered(left, right, "<");
    }
    if (op === ">=") {
      return compareEq(left, right) || compareOrdered(left, right, ">");
    }
    if (op === "+") {
      const sum = Number(firstValue(left)) + Number(firstValue(right));
      return Number.isNaN(sum) ? Number.NaN : sum;
    }
    if (op === "-") {
      const diff = Number(firstValue(left)) - Number(firstValue(right));
      return Number.isNaN(diff) ? Number.NaN : diff;
    }
    if (op === "*") {
      const product = Number(firstValue(left)) * Number(firstValue(right));
      return Number.isNaN(product) ? Number.NaN : product;
    }
    if (op === "div") {
      const quotient = Number(firstValue(left)) / Number(firstValue(right));
      return Number.isNaN(quotient) ? Number.NaN : quotient;
    }
    if (op === "mod") {
      const remainder = Number(firstValue(left)) % Number(firstValue(right));
      return Number.isNaN(remainder) ? Number.NaN : remainder;
    }

    return null;
  }

  private stringPair(fn: string, args: XPathAstNode[], context: XPathContext, node: XPathNode): [string, string] {
    requireArity(fn, args, 2);
    return [asXPathString(this.eval(args[0], context, node)), asXPathString(this.eval(args[1], context, node))];
  }

  private evalFunction(name: string, args: XPathAstNode[], context: XPathContext, node: XPathNode): unknown {
    const fn = name.toLowerCase();

    if (fn === "current") {
      return context.current;
    }
    if (fn === "not") {
      if (args.length !== 1) {
        return null;
      }
      return !toYangBool(this.eval(args[0], context, node));
    }
    if (fn === "true") {
      return true;
    }
    if (fn === "false") {
      return false;
    }
    if (fn === "count") {
      if (args.length !== 1) {
        return 0;
      }
      const value = this.eval(args[0], context, node);
      return isNodeSet(value) ? value.length : value == null ? 0 : 1;
    }
    if (fn === "string") {
      if (args.length !== 1) {
        return "";
      }
      const value = firstValue(this.eval(args[0], context, node));
      return value == null ? "" : String(value);
    }
    if (fn === "number") {
      if (args.length !== 1) {
        return Number.NaN;
      }
      const value = firstValue(this.eval(args[0], context, node));
      const numberValue = Number(value);
      return Number.isNaN(numberValue) ? Number.NaN : numberValue;
    }
    if (fn === "boolean") {
      if (args.length !== 1) {
        return false;
      }
      return toYangBool(this.eval(args[0], context, node));
    }
    if (fn === "xt:utf8-length") {
      requireArity(fn, args, 1);
      const value = asXPathString(this.eval(args[0], context, node));
      if (/[\uD800-\uDFFF]/u.test(value)) {
        throw new XPathEvaluationError("xt:utf8-length() expects valid Unicode");
      }
      return new TextEncoder().encode(value).length;
    }
    if (fn === "string-length") {
      if (args.length !== 1) {
        return 0;
      }
      const value = firstValue(this.eval(args[0], context, node));
      return value == null ? 0 : String(value).length;
    }
    if (fn === "concat") {
      return args.map((arg) => String(firstValue(this.eval(arg, context, node)) ?? "")).join("");
    }
    if (fn === "contains") {
      const [source, needle] = this.stringPair(fn, args, context, node);
      return source.includes(needle);
    }
    if (fn === "starts-with") {
      const [source, needle] = this.stringPair(fn, args, context, node);
      return source.startsWith(needle);
    }
    if (fn === "substring") {
      if (args.length !== 2 && args.length !== 3) {
        throw new XPathEvaluationError(`${fn}() expects 2 or 3 arguments, got ${args.length}`);
      }
      const source = asXPathString(this.eval(args[0], context, node));
      const start = xpathRound(asXPathNumber(this.eval(args[1], context, node)));
      const end =
        args.length === 3 ? start + xpathRound(asXPathNumber(this.eval(args[2], context, node))) : Number.POSITIVE_INFINITY;
      return substringOf(source, start, end);
    }
    if (fn === "substring-before") {
      const [source, needle] = this.stringPair(fn, args, context, node);
      const index = source.indexOf(needle);
      if (index < 0) {
        return "";
      }
      return source.slice(0, index);
    }
    if (fn === "substring-after") {
      const [source, needle] = this.stringPair(fn, args, context, node);
      const index = source.indexOf(needle);
      if (index < 0) {
        return "";
      }
      return source.slice(index + needle.length);
    }
    if (fn === "translate") {
      if (args.length !== 3) {
        return "";
      }
      const source = String(firstValue(this.eval(args[0], context, node)) ?? "");
      const fromChars = String(firstValue(this.eval(args[1], context, node)) ?? "");
      const toChars = String(firstValue(this.eval(args[2], context, node)) ?? "");
      if (fromChars.length === 0) {
        return source;
      }
      const map = new Map<string, string | null>();
      for (let i = 0; i < fromChars.length; i += 1) {
        map.set(fromChars[i], i < toChars.length ? toChars[i] : null);
      }
      let out = "";
      for (const ch of source) {
        if (!map.has(ch)) {
          out += ch;
          continue;
        }
        const replacement = map.get(ch);
        if (replacement != null) {
          out += replacement;
        }
      }
      return out;
    }
    if (fn === "deref") {
      if (args.length !== 1) {
        return [];
      }
      const start = context.current ?? node;
      const raw = this.eval(args[0], context, start);
      const sourceNodes = isNodeSet(raw) ? raw : isNode(raw) ? [raw] : [];
      const results: XPathNode[] = [];
      for (const sourceNode of sourceNodes) {
        const typeShape = sourceNode.schema?.type as Record<string, unknown> | undefined;
        if (!typeShape || typeShape.name !== "leafref") {
          continue;
        }
        const leafrefPath = typeShape.path as XPathPathNode | undefined;
        if (!leafrefPath || leafrefPath.kind !== "path") {
          continue;
        }
        const targets = this.evalPath(leafrefPath, context, sourceNode);
        for (const target of targets) {
          if (target.data === sourceNode.data) {
            results.push(target);
          }
        }
      }
      return results;
    }

    if (fn === "derived-from" || fn === "derived-from-or-self") {
      if (args.length !== 2) {
        return false;
      }
      const rootSchema = context.root?.schema;
      if (!(rootSchema instanceof YangModule)) {
        return false;
      }
      const importer = rootSchema;
      // Predicate arguments use the cursor; current() retains the expression origin.
      const start = node;
      let v1: unknown = this.eval(args[0], context, start);
      if (isNodeSet(v1)) {
        if (v1.length === 0) {
          return false;
        }
        v1 = v1[0].data;
      } else if (isNode(v1)) {
        v1 = v1.data;
      } else {
        v1 = firstValue(v1);
      }
      if (typeof v1 !== "string") {
        return false;
      }
      const v2Raw = this.eval(args[1], context, start);
      const v2 = firstValue(v2Raw);
      if (typeof v2 !== "string") {
        return false;
      }
      if (fn === "derived-from") {
        return isDerivedFromStrictQNames(importer, v1, v2);
      }
      return isDerivedFromOrSelfQNames(importer, v1, v2);
    }

    throw unknownFunctionError(name);
  }
}
