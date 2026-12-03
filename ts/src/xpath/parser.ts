import { XPathSyntaxError, YangSyntaxError } from "../core/errors";
import { XPathAstNode, XPathFunctionNode, XPathPathNode, forgetPathCacheKey, isWildcardStep, stepPrefix } from "./ast";
import { unknownFunctionError, XPATH_FUNCTION_NAMES } from "./functions";
import { XPathToken, tokenizeXPath } from "./tokenizer";

const COMPARISON_OPS = new Set(["=", "!=", "<", ">", "<=", ">="]);
const ADDITIVE_OPS = new Set(["+", "-"]);

class XPathParser {
  private readonly tokens: XPathToken[];

  private position = 0;

  /** Non-path nodes that are context-free, the same propagation as Python's `(node, is_cacheable)`. */
  private readonly cacheable = new WeakSet<XPathAstNode>();

  constructor(private readonly expression: string) {
    this.tokens = tokenizeXPath(expression);
  }

  parse(): XPathAstNode {
    if (this.current().kind === "eof") {
      throw new XPathSyntaxError("Empty expression", { expression: this.expression, position: 0 });
    }
    const node = this.parseExpression();
    this.expectEof();
    return node;
  }

  private expectEof(): void {
    const token = this.current();
    if (token.kind !== "eof") {
      throw new XPathSyntaxError(`Unexpected token: ${token.value || token.kind}`, {
        expression: this.expression,
        position: token.position
      });
    }
  }

  private current(): XPathToken {
    return this.tokens[this.position] ?? { kind: "eof", value: "", position: this.expression.length };
  }

  private consume(expectedKind?: XPathToken["kind"]): XPathToken {
    const token = this.current();
    if (expectedKind && token.kind !== expectedKind) {
      throw new XPathSyntaxError(`Expected ${expectedKind}, got ${token.kind} (${token.value})`, {
        expression: this.expression,
        position: token.position
      });
    }
    this.position += 1;
    return token;
  }

  private isCacheable(node: XPathAstNode): boolean {
    return node.kind === "path" ? node.isCacheable === true : this.cacheable.has(node);
  }

  private binary(operator: string, left: XPathAstNode, right: XPathAstNode): XPathAstNode {
    const node: XPathAstNode = { kind: "binary", operator, left, right };
    if (this.isCacheable(left) && this.isCacheable(right)) {
      this.cacheable.add(node);
    }
    return node;
  }

  private isKeyword(value: string): boolean {
    const token = this.current();
    return token.kind === "identifier" && token.value.toLowerCase() === value.toLowerCase();
  }

  private parseExpression(): XPathAstNode {
    return this.parseLogicalOr();
  }

  private parseLogicalOr(): XPathAstNode {
    let left = this.parseLogicalAnd();
    while (this.isKeyword("or")) {
      this.consume();
      const right = this.parseLogicalAnd();
      left = this.binary("or", left, right);
    }
    return left;
  }

  private parseLogicalAnd(): XPathAstNode {
    let left = this.parseComparison();
    while (this.isKeyword("and")) {
      this.consume();
      const right = this.parseComparison();
      left = this.binary("and", left, right);
    }
    return left;
  }

  private parseComparison(): XPathAstNode {
    let left = this.parseAdditive();
    const token = this.current();
    if (token.kind === "operator" && COMPARISON_OPS.has(token.value)) {
      const op = this.consume("operator").value;
      const right = this.parseAdditive();
      left = this.binary(op, left, right);
    }
    return left;
  }

  private parseAdditive(): XPathAstNode {
    let left = this.parseMultiplicative();
    while (true) {
      const token = this.current();
      if (token.kind === "operator" && ADDITIVE_OPS.has(token.value)) {
        const op = this.consume("operator").value;
        const right = this.parseMultiplicative();
        left = this.binary(op, left, right);
      } else {
        return left;
      }
    }
  }

  private parseMultiplicative(): XPathAstNode {
    let left = this.parseUnary();
    while (true) {
      const token = this.current();
      if (token.kind === "slash" || (token.kind === "operator" && token.value === "//")) {
        this.consume();
        const right = this.parsePath(false, undefined, true, token.value === "//");
        left = this.binary("/", left, right);
      } else if (token.kind === "operator" && token.value === "*") {
        this.consume("operator");
        const right = this.parseUnary();
        left = this.binary("*", left, right);
      } else if (this.isKeyword("div") || this.isKeyword("mod")) {
        // XPath 1.0 §3.7: div/mod after an operand are multiplicative operators.
        const op = this.consume().value.toLowerCase();
        const right = this.parseUnary();
        left = this.binary(op, left, right);
      } else {
        return left;
      }
    }
  }

  private parseUnary(): XPathAstNode {
    const token = this.current();
    if (token.kind === "operator" && token.value === "-") {
      this.consume("operator");
      const operand = this.parseUnary();
      return { kind: "binary", operator: "-", left: { kind: "literal", value: 0 }, right: operand };
    }
    if (token.kind === "operator" && token.value === "+") {
      this.consume("operator");
      return this.parseUnary();
    }
    if (this.isKeyword("not")) {
      this.consume();
      this.consume("paren_open");
      const arg = this.parseExpression();
      this.consume("paren_close");
      return { kind: "function", name: "not", args: [arg] };
    }
    return this.parsePrimary();
  }

  private parsePrimary(): XPathAstNode {
    const token = this.current();

    if (token.kind === "string") {
      return { kind: "literal", value: this.consume("string").value };
    }

    if (token.kind === "number") {
      const raw = this.consume("number").value;
      const parsed = raw.includes(".") ? Number.parseFloat(raw) : Number.parseInt(raw, 10);
      if (Number.isNaN(parsed)) {
        throw new XPathSyntaxError(`Invalid number: ${raw}`, {
          expression: this.expression,
          position: token.position
        });
      }
      const literal: XPathAstNode = { kind: "literal", value: parsed };
      if (!raw.includes(".")) {
        this.cacheable.add(literal);
      }
      return literal;
    }

    if (token.kind === "identifier") {
      if (this.isKeyword("true")) {
        this.consume();
        if (this.current().kind === "paren_open") {
          this.consume("paren_open");
          this.consume("paren_close");
        }
        return { kind: "literal", value: true };
      }
      if (this.isKeyword("false")) {
        this.consume();
        if (this.current().kind === "paren_open") {
          this.consume("paren_open");
          this.consume("paren_close");
        }
        return { kind: "literal", value: false };
      }
      const next = this.tokens[this.position + 1];
      if (next?.kind === "paren_open") {
        return this.parseFunctionCall();
      }
      return this.parsePath(false);
    }

    if (token.kind === "dot") {
      this.consume("dot");
      if (this.current().kind === "paren_open") {
        this.consume("paren_open");
        this.consume("paren_close");
        return { kind: "function", name: "current", args: [] };
      }
      return this.parsePath(false, ".");
    }

    if (token.kind === "dotdot") {
      return this.parsePath(false);
    }

    if (token.kind === "slash" || (token.kind === "operator" && token.value === "//")) {
      this.consume();
      return this.parsePath(true, undefined, true, token.value === "//");
    }

    if (token.kind === "paren_open") {
      this.consume("paren_open");
      // A leading literal that is not a value list, such as (1 >= ../a), is the
      // left operand. Put it back and parse the parenthesized expression.
      if (this.current().kind === "string" || this.current().kind === "number") {
        const mark = this.position;
        const first = this.parsePrimary();
        if (first.kind === "literal" && this.current().kind === "comma") {
          const values: unknown[] = [first.value];
          while (this.current().kind === "comma") {
            this.consume("comma");
            const nextLiteral = this.parsePrimary();
            if (nextLiteral.kind !== "literal") {
              throw new XPathSyntaxError("Value list may only contain literals", {
                expression: this.expression,
                position: this.current().position
              });
            }
            values.push(nextLiteral.value);
          }
          this.consume("paren_close");
          return { kind: "literal", value: values };
        }
        if (this.current().kind === "paren_close") {
          this.consume("paren_close");
          return first;
        }
        this.position = mark;
      }
      const inner = this.parseExpression();
      this.consume("paren_close");
      return inner;
    }

    throw new XPathSyntaxError(`Unexpected token: ${token.value || token.kind}`, {
      expression: this.expression,
      position: token.position
    });
  }

  private parseFunctionCall(): XPathAstNode {
    const name = this.consume("identifier").value;
    this.consume("paren_open");
    const args: XPathAstNode[] = [];
    if (this.current().kind !== "paren_close") {
      args.push(this.parseExpression());
      while (this.current().kind === "comma") {
        this.consume("comma");
        args.push(this.parseExpression());
      }
    }
    this.consume("paren_close");
    if (!XPATH_FUNCTION_NAMES.has(name.toLowerCase())) {
      throw unknownFunctionError(name, this.expression);
    }
    const node: XPathFunctionNode = { kind: "function", name, args };
    return node;
  }

  private parsePath(isAbsolute: boolean, firstStep?: string, allowPredicate = true, leadingDescendant = false): XPathAstNode {
    const segments: XPathPathNode["segments"] = [];
    let isCacheable = isAbsolute;
    const hasStep = () => ["dot", "dotdot", "identifier"].includes(this.current().kind);
    const addDescendantMarker = () => {
      if (!hasStep()) {
        throw new XPathSyntaxError("Expected a step after '//'", {
          expression: this.expression,
          position: this.current().position
        });
      }
      // Empty step represents the descendant-or-self part of the abbreviation.
      segments.push({ step: "" });
    };
    if (leadingDescendant) addDescendantMarker();

    const pushStep = (step: string): boolean => {
      const segment: XPathPathNode["segments"][number] = { step };
      if (step.endsWith(":*")) {
        // The binding depends on the module that wrote the expression, so a
        // run-wide cache keyed by path text must not share it.
        isCacheable = false;
      }
      segments.push(segment);
      while (this.current().kind === "bracket_open") {
        if (!allowPredicate) {
          throw new XPathSyntaxError("Predicates are not allowed in this path context", {
            expression: this.expression,
            position: this.current().position
          });
        }
        this.consume("bracket_open");
        const pred = this.parseExpression();
        isCacheable = isCacheable && this.isCacheable(pred);
        if (segment.predicate === undefined) {
          segment.predicate = pred;
        } else {
          segment.predicate = { kind: "binary", operator: "and", left: segment.predicate, right: pred };
        }
        this.consume("bracket_close");
      }
      if (this.current().kind === "slash") {
        this.consume("slash");
        return true;
      }
      const token = this.current();
      if (token.kind === "operator" && token.value === "//") {
        this.consume("operator");
        addDescendantMarker();
        return true;
      }
      return false;
    };

    if (firstStep !== undefined) {
      // Stop when '.' is not followed by '/', so `. div 2` leaves div for
      // the multiplicative operator instead of treating it as a step name.
      if (!pushStep(firstStep)) {
        const node: XPathPathNode = { kind: "path", segments, isAbsolute, isCacheable };
        return node;
      }
    }

    while (hasStep()) {
      const step = this.consume().value;
      if (!pushStep(step)) {
        break;
      }
    }

    const node: XPathPathNode = { kind: "path", segments, isAbsolute, isCacheable };
    return node;
  }

  parsePathExpression(options: { allowPredicate?: boolean } = {}): XPathAstNode {
    const allowPredicate = options.allowPredicate ?? true;
    if (this.current().kind === "eof") {
      throw new XPathSyntaxError("Empty path expression", {
        expression: this.expression,
        position: 0
      });
    }
    let isAbsolute = false;
    if (this.current().kind === "slash") {
      isAbsolute = true;
      this.consume("slash");
    }
    const node = this.parsePath(isAbsolute, undefined, allowPredicate);
    this.expectEof();
    if (node.kind === "path") {
      for (const segment of node.segments) {
        if (!segment.step) {
          throw new XPathSyntaxError("Descendant steps are not allowed in a schema path", {
            expression: this.expression
          });
        }
        if (isWildcardStep(segment.step)) {
          throw new XPathSyntaxError(`Wildcard '${segment.step}' is not allowed in a schema path`, {
            expression: this.expression
          });
        }
      }
    }
    return node;
  }
}

export function parseXPath(expression: string): XPathAstNode {
  return new XPathParser(expression).parse();
}

export function parseXPathPath(expression: string, options: { allowPredicate?: boolean } = {}): XPathAstNode {
  return new XPathParser(expression).parsePathExpression(options);
}

/**
 * Bind each `prefix:name` and `prefix:*` step in `node` to the module `resolve` names for its
 * prefix, in the module that wrote the expression (RFC 7950 §6.4.1). An unbound prefix is a
 * load error, as for `augment` and `deviation` paths.
 */
export function bindXPathPrefixes(
  node: XPathAstNode | undefined,
  resolve: (prefix: string) => string | undefined,
  expression = ""
): void {
  if (!node) return;
  switch (node.kind) {
    case "path":
      for (const segment of node.segments) {
        const prefix = stepPrefix(segment.step);
        if (prefix !== undefined) {
          const module = resolve(prefix);
          if (module === undefined) {
            throw new YangSyntaxError(`xpath: unknown prefix '${prefix}' in '${segment.step}' of '${expression}'`);
          }
          segment.module = module;
        }
        bindXPathPrefixes(segment.predicate, resolve, expression);
      }
      forgetPathCacheKey(node);
      return;
    case "binary":
      bindXPathPrefixes(node.left, resolve, expression);
      bindXPathPrefixes(node.right, resolve, expression);
      return;
    case "function":
      for (const arg of node.args) bindXPathPrefixes(arg, resolve, expression);
      return;
    default:
  }
}

/** Prefixes of the `prefix:name` and `prefix:*` steps in `node`, without duplicates. */
export function xpathPrefixes(node: XPathAstNode | undefined, found: Set<string> = new Set()): Set<string> {
  if (!node) return found;
  switch (node.kind) {
    case "path":
      for (const segment of node.segments) {
        const prefix = stepPrefix(segment.step);
        if (prefix !== undefined) found.add(prefix);
        xpathPrefixes(segment.predicate, found);
      }
      break;
    case "binary":
      xpathPrefixes(node.left, found);
      xpathPrefixes(node.right, found);
      break;
    case "function":
      for (const arg of node.args) xpathPrefixes(arg, found);
      break;
    default:
  }
  return found;
}
