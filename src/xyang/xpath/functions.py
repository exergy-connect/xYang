"""
Built-in XPath functions for xpath.

Signature: (ev, ast, ctx, node) -> Any.
ctx and node follow the same contract as evaluator methods.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from ..errors import UnsupportedXPathError, XPathEvaluationError
from .ast import FunctionCallNode
from .node import Context, Node

if TYPE_CHECKING:
    from .evaluator import XPathEvaluator
from .utils import first_value, is_nodeset, yang_bool


def f_current(ev: "XPathEvaluator", ast: FunctionCallNode, ctx: Context, node: Node) -> Any:
    """current() returns the validation anchor (as a Node) so current()/child works."""
    return ctx.current if ctx.current is not None else None


def f_not(ev: "XPathEvaluator", ast: FunctionCallNode, ctx: Context, node: Node) -> Any:
    if len(ast.args) != 1:
        return None
    return not yang_bool(ev.eval(ast.args[0], ctx, node))


def f_true(ev: "XPathEvaluator", ast: FunctionCallNode, ctx: Context, node: Node) -> Any:
    return True


def f_false(ev: "XPathEvaluator", ast: FunctionCallNode, ctx: Context, node: Node) -> Any:
    return False


def f_count(ev: "XPathEvaluator", ast: FunctionCallNode, ctx: Context, node: Node) -> Any:
    if len(ast.args) != 1:
        return 0
    val = ev.eval(ast.args[0], ctx, node)
    return len(val) if is_nodeset(val) else 1


def f_string(ev: "XPathEvaluator", ast: FunctionCallNode, ctx: Context, node: Node) -> Any:
    if len(ast.args) != 1:
        return ""
    v = first_value(ev.eval(ast.args[0], ctx, node))
    return "" if v is None else str(v)


def _as_xpath_string(ev: "XPathEvaluator", arg: Any, ctx: Context, node: Node) -> str:
    """XPath 1.0 string conversion, the same as ``string()`` for one argument."""
    v = first_value(ev.eval(arg, ctx, node))
    return "" if v is None else str(v)


def _require_arity(ast: FunctionCallNode, expected: int) -> None:
    """Wrong arity raises ``XPathEvaluationError``. Validation reports that as ``xpath-error``."""
    if len(ast.args) != expected:
        raise XPathEvaluationError(f"{ast.name.lower()}() expects {expected} arguments, got {len(ast.args)}")


def _as_xpath_number(ev: "XPathEvaluator", arg: Any, ctx: Context, node: Node) -> float:
    """XPath 1.0 number conversion, the same as ``number()`` for one argument."""
    v = first_value(ev.eval(arg, ctx, node))
    try:
        return float(v)
    except (TypeError, ValueError):
        return float("nan")


def _xpath_round(value: float) -> float:
    """XPath 1.0 ``round``: half toward +∞. NaN and infinities are unchanged."""
    if math.isnan(value) or math.isinf(value):
        return value
    if value == 0.0:
        return value
    if -0.5 <= value < 0.0:
        return -0.0
    return float(math.floor(value + 0.5))


def _substring_offset(boundary: float, length: int) -> int:
    """0-based index of a 1-based position boundary, clamped to ``[0, length]``."""
    if not boundary > 1:
        return 0
    index = int(boundary) - 1
    if index > length:
        return length
    return index


def _substring_slice(source: str, start: float, end: float) -> str:
    """Characters whose 1-based position ``p`` satisfies ``start <= p < end`` (IEEE)."""
    if math.isnan(start) or math.isnan(end) or (math.isinf(start) and start > 0) or (math.isinf(end) and end < 0):
        return ""
    n = len(source)
    lo = _substring_offset(start, n)
    hi = n if math.isinf(end) else _substring_offset(end, n)
    if lo >= hi:
        return ""
    return source[lo:hi]


def f_contains(ev: "XPathEvaluator", ast: FunctionCallNode, ctx: Context, node: Node) -> Any:
    """contains(source, needle): true when needle occurs in source. Empty needle is true."""
    _require_arity(ast, 2)
    source = _as_xpath_string(ev, ast.args[0], ctx, node)
    needle = _as_xpath_string(ev, ast.args[1], ctx, node)
    return needle in source


def f_starts_with(ev: "XPathEvaluator", ast: FunctionCallNode, ctx: Context, node: Node) -> Any:
    """starts-with(source, needle): true when source begins with needle. Empty needle is true."""
    _require_arity(ast, 2)
    source = _as_xpath_string(ev, ast.args[0], ctx, node)
    needle = _as_xpath_string(ev, ast.args[1], ctx, node)
    return source.startswith(needle)


def _split_on_needle(
    ev: "XPathEvaluator", ast: FunctionCallNode, ctx: Context, node: Node
) -> tuple[str, str, int]:
    _require_arity(ast, 2)
    source = _as_xpath_string(ev, ast.args[0], ctx, node)
    needle = _as_xpath_string(ev, ast.args[1], ctx, node)
    return source, needle, source.find(needle)


def f_substring(ev: "XPathEvaluator", ast: FunctionCallNode, ctx: Context, node: Node) -> Any:
    """substring(source, start [, length]): XPath 1.0, 1-based, rounded half toward +∞.

    ``substring('12345', 1.5, 2.6)`` is ``234``. ``substring('12345', 0, 3)`` is ``12``.
    Two or three arguments; any other count is an evaluation error.
    """
    count = len(ast.args)
    if count != 2 and count != 3:
        raise XPathEvaluationError(f"{ast.name.lower()}() expects 2 or 3 arguments, got {count}")
    source = _as_xpath_string(ev, ast.args[0], ctx, node)
    start = _xpath_round(_as_xpath_number(ev, ast.args[1], ctx, node))
    if count == 3:
        end = start + _xpath_round(_as_xpath_number(ev, ast.args[2], ctx, node))
    else:
        end = float("inf")
    return _substring_slice(source, start, end)


def f_substring_before(ev: "XPathEvaluator", ast: FunctionCallNode, ctx: Context, node: Node) -> Any:
    """Substring preceding the first needle. Empty when needle is empty or absent."""
    source, _needle, index = _split_on_needle(ev, ast, ctx, node)
    return source[:index] if index >= 0 else ""


def f_substring_after(ev: "XPathEvaluator", ast: FunctionCallNode, ctx: Context, node: Node) -> Any:
    """Substring following the first needle. Empty needle returns the whole source."""
    source, needle, index = _split_on_needle(ev, ast, ctx, node)
    return source[index + len(needle) :] if index >= 0 else ""


def f_number(ev: "XPathEvaluator", ast: FunctionCallNode, ctx: Context, node: Node) -> Any:
    if len(ast.args) != 1:
        return float("nan")
    v = first_value(ev.eval(ast.args[0], ctx, node))
    try:
        return float(v)
    except (TypeError, ValueError):
        return float("nan")


def f_bool(ev: "XPathEvaluator", ast: FunctionCallNode, ctx: Context, node: Node) -> Any:
    if len(ast.args) != 1:
        return False
    return yang_bool(ev.eval(ast.args[0], ctx, node))


def f_string_length(ev: Any, ast: Any, ctx: Any, node: Any) -> Any:
    if len(ast.args) != 1:
        return 0
    v = first_value(ev.eval(ast.args[0], ctx, node))
    return 0 if v is None else len(str(v))


def f_utf8_length(ev: "XPathEvaluator", ast: FunctionCallNode, ctx: Context, node: Node) -> int:
    _require_arity(ast, 1)
    value = f_string(ev, ast, ctx, node)
    try:
        return len(value.encode("utf-8"))
    except UnicodeEncodeError as exc:
        raise XPathEvaluationError("xt:utf8-length() expects valid Unicode") from exc


def f_concat(ev: "XPathEvaluator", ast: FunctionCallNode, ctx: Context, node: Node) -> Any:
    parts = []
    for arg in ast.args:
        v = first_value(ev.eval(arg, ctx, node))
        parts.append("" if v is None else str(v))
    return "".join(parts)


def f_translate(ev: Any, ast: Any, ctx: Any, node: Any) -> Any:
    if len(ast.args) != 3:
        return ""
    source = str(first_value(ev.eval(ast.args[0], ctx, node)) or "")
    from_chars = str(ev.eval(ast.args[1], ctx, node) or "").strip("'\"")
    to_chars = str(ev.eval(ast.args[2], ctx, node) or "").strip("'\"")
    if not from_chars:
        return source
    trans = {
        ord(c): (to_chars[i] if i < len(to_chars) else None)
        for i, c in enumerate(from_chars)
    }
    return source.translate(trans)


def f_deref(ev: "XPathEvaluator", ast: FunctionCallNode, ctx: Context, node: Node) -> Any:
    """
    deref(path): resolve a leafref to its target nodes.
    1. Evaluate path argument to get source nodes.
    2. Read leafref PathNode from schema of each source node.
    3. Resolve that path — absolute from ctx.root, relative from src itself.
    4. Filter targets whose data matches the source value.
    5. Return matching nodes; use deref(...)/.. to get the parent container.
    """
    if len(ast.args) != 1:
        return []

    # Evaluate argument from context node so e.g. deref(../child_fk) in a predicate
    # uses the node the must is attached to, not the predicate's cursor.
    start = ctx.current if ctx.current is not None else node
    raw = ev.eval(ast.args[0], ctx, start)
    source_nodes = (
        raw if is_nodeset(raw) else [raw] if isinstance(raw, Node) else []
    )
    if not source_nodes:
        return []

    from .schema_nav import SchemaNav

    results: list[Node] = []
    for src in source_nodes:
        leafref_path = SchemaNav.leafref_path(src.schema)
        if leafref_path is None:
            continue
        targets = ev.eval_path(leafref_path, ctx, src)
        for t in targets:
            if t.data == src.data:
                results.append(t)
    return results


def _derived_from(
    ev: "XPathEvaluator",
    ast: FunctionCallNode,
    ctx: Context,
    node: Node,
    predicate: Callable[[Any, str, str], bool],
) -> bool:
    if len(ast.args) != 2:
        return False
    from ..module import YangModule

    root_schema = ctx.root.schema if ctx.root is not None else None
    if not isinstance(root_schema, YangModule):
        return False
    # XPath function arguments use the evaluation cursor; only current()
    # uses the fixed expression origin (RFC 7950 section 10.1.1).
    v1 = ev.eval(ast.args[0], ctx, node)
    if is_nodeset(v1):
        if not v1:
            return False
        v1 = v1[0].data
    elif isinstance(v1, Node):
        v1 = v1.data
    else:
        v1 = first_value(v1)
    if not isinstance(v1, str):
        return False
    v2 = first_value(ev.eval(ast.args[1], ctx, node))
    if not isinstance(v2, str):
        return False
    return predicate(root_schema, v1, v2)


def f_derived_from(ev: "XPathEvaluator", ast: FunctionCallNode, ctx: Context, node: Node) -> Any:
    """derived-from(identityref, identity) — value is strict descendant of target (RFC 7950)."""
    from ..identity_graph import is_derived_from_strict_qnames

    return _derived_from(ev, ast, ctx, node, is_derived_from_strict_qnames)


def f_derived_from_or_self(ev: "XPathEvaluator", ast: FunctionCallNode, ctx: Context, node: Node) -> Any:
    """derived-from-or-self(identityref, identity) — equal or strict descendant."""
    from ..identity_graph import is_derived_from_or_self_qnames

    return _derived_from(ev, ast, ctx, node, is_derived_from_or_self_qnames)


FUNCTIONS = {
    "current": f_current,
    "not": f_not,
    "true": f_true,
    "false": f_false,
    "count": f_count,
    "string": f_string,
    "number": f_number,
    "boolean": f_bool,  # XPath 1.0 (RFC 7950 when/must)
    "xt:utf8-length": f_utf8_length,
    "string-length": f_string_length,
    "concat": f_concat,
    "contains": f_contains,
    "starts-with": f_starts_with,
    "substring": f_substring,
    "substring-before": f_substring_before,
    "substring-after": f_substring_after,
    "translate": f_translate,
    "deref": f_deref,
    "derived-from": f_derived_from,
    "derived-from-or-self": f_derived_from_or_self,
}

# Same code string in the TypeScript dispatcher (ts/src/xpath/functions.ts).
UNKNOWN_FUNCTION_CODE = "xpath-unknown-function"


def unknown_function_error(name: str, expression: str | None = None) -> UnsupportedXPathError:
    """Compile/eval error for a function name that is not in ``FUNCTIONS``."""
    key = name.lower()
    return UnsupportedXPathError(
        f"{UNKNOWN_FUNCTION_CODE}: unknown XPath function '{key}'",
        expression=expression,
        construct=key,
        code=UNKNOWN_FUNCTION_CODE,
    )
