"""
XPath evaluator for xpath.

Stateless YANG XPath evaluator.
ctx is passed unchanged through the entire evaluation of one expression.
node is replaced on every path step.
"""

from __future__ import annotations

import logging
import math
from typing import Any, Optional
from collections.abc import Callable, Collection

from .ast import (
    ASTNode,
    BinaryOpNode,
    FunctionCallNode,
    LiteralNode,
    PathNode,
    PathSegment,
)
from ..errors import XPathSyntaxError
from ..module import YangModule
from .functions import FUNCTIONS, unknown_function_error
from .node import Context, Node
from .schema_nav import SchemaNav
from .utils import (
    compare_eq,
    compare_gt,
    compare_lt,
    first_value,
    is_nodeset,
    node_chain,
    yang_bool,
)

logger = logging.getLogger(__name__)


def _bin_plus(left: Any, right: Any) -> Any:
    lv, rv = first_value(left), first_value(right)
    try:
        return float(lv) + float(rv)
    except (TypeError, ValueError):
        return float("nan")


def _bin_minus(left: Any, right: Any) -> Any:
    lv, rv = first_value(left), first_value(right)
    try:
        return float(lv) - float(rv)
    except (TypeError, ValueError):
        return float("nan")


def _bin_mul(left: Any, right: Any) -> Any:
    lv, rv = first_value(left), first_value(right)
    try:
        return float(lv) * float(rv)
    except (TypeError, ValueError):
        return float("nan")


def _bin_div(left: Any, right: Any) -> Any:
    lv, rv = first_value(left), first_value(right)
    try:
        dividend = float(lv)
        divisor = float(rv)
    except (TypeError, ValueError):
        return float("nan")
    try:
        return dividend / divisor
    except ZeroDivisionError:
        # XPath 1.0 div is IEEE 754: ±Infinity, and NaN for 0/0.
        if dividend == 0.0 or math.isnan(dividend):
            return float("nan")
        return math.copysign(float("inf"), dividend * math.copysign(1.0, divisor))


def _bin_mod(left: Any, right: Any) -> Any:
    """Truncating remainder, same as JavaScript `%` (XPath 1.0 mod)."""
    lv, rv = first_value(left), first_value(right)
    try:
        return math.fmod(float(lv), float(rv))
    except (TypeError, ValueError):
        return float("nan")


_BINARY_OP_HANDLERS: dict[str, Callable[[Any, Any], Any]] = {
    "=": compare_eq,
    "!=": lambda l, r: not compare_eq(l, r),
    "<": compare_lt,
    ">": compare_gt,
    "<=": lambda l, r: compare_eq(l, r) or compare_lt(l, r),
    ">=": lambda l, r: compare_eq(l, r) or compare_gt(l, r),
    "+": _bin_plus,
    "-": _bin_minus,
    "*": _bin_mul,
    "div": _bin_div,
    "mod": _bin_mod,
}


def leafref_member(value: Any) -> Any:
    """Membership key of a leafref value: JSON ``true`` is not the number 1 (``True == 1`` in Python)."""
    return (bool, value) if isinstance(value, bool) else value


def _value_set(nodes: list[Node]) -> Collection[Any]:
    """``frozenset`` of the nodes' membership keys; a list when some value (container, list) is unhashable."""
    values = [leafref_member(n.data) for n in nodes]
    try:
        return frozenset(values)
    except TypeError:
        return values


class XPathEvaluator:
    """
    Stateless YANG XPath evaluator.
    The same evaluator instance can be reused across expressions.
    Path results are cached per run in ctx.path_cache (absolute and relative).
    """

    __slots__ = ("_cache_lookups", "_cache_hits")

    def __init__(self) -> None:
        self._cache_lookups = 0
        self._cache_hits = 0

    def clear_cache_stats(self) -> None:
        """Reset cache stats. Call at start of each validation run."""
        self._cache_lookups = 0
        self._cache_hits = 0

    def get_cache_stats(self) -> dict[str, Any]:
        """Return cache hit ratio and efficiency stats for the current run."""
        return {
            "lookups": self._cache_lookups,
            "hits": self._cache_hits,
            "hit_ratio": (
                self._cache_hits / self._cache_lookups
                if self._cache_lookups else 0.0
            ),
        }

    def eval(self, ast: ASTNode, ctx: Context, node: Node) -> Any:
        """
        Evaluate one XPath expression.

        If ctx.path_cache is not None, it is used as a global cache. Only absolute
        cacheable paths (see eval_path) are looked up and stored there; relative
        paths are never cached, even within the same expression.
        """
        return ast.accept(self, ctx, node)

    def _eval_inner(self, ast: ASTNode, ctx: Context, node: Node) -> Any:
        """Evaluate and return value. Used for predicates and composition."""
        if isinstance(ast, LiteralNode):
            return ast.value
        if isinstance(ast, PathNode):
            return self.eval_path(ast, ctx, node)
        if isinstance(ast, BinaryOpNode):
            return self._eval_binary_inner(ast, ctx, node)
        if isinstance(ast, FunctionCallNode):
            return self._eval_function_inner(ast, ctx, node)
        return ast.accept(self, ctx, node)

    # ------------------------------------------------------------------
    # Path
    # ------------------------------------------------------------------

    def eval_path(self, path: PathNode, ctx: Context, node: Node) -> list[Node]:
        """
        Resolve a path expression. Returns node-set.
        Only absolute, cacheable paths use ctx.path_cache (global cache).
        Cacheability is determined statically during parsing (path.is_cacheable).
        """
        key = _path_cache_key(path)
        path_cache = ctx.path_cache
        if path_cache is not None and path.is_cacheable:
            self._cache_lookups += 1
            if logger.isEnabledFor(logging.DEBUG):
                logger.debug(
                    "path_cache lookup #%d path=%r key=%r node=%r",
                    self._cache_lookups,
                    path.to_string(),
                    key,
                    node.data,
                )
            if key in path_cache:
                self._cache_hits += 1
                if logger.isEnabledFor(logging.DEBUG):
                    logger.debug("path_cache HIT #%d key=%r", self._cache_hits, key)
                return path_cache[key]

        nodes = self._eval_path_inner(path, ctx, node)

        if path_cache is not None and path.is_cacheable:
            path_cache[key] = nodes
            if logger.isEnabledFor(logging.DEBUG):
                logger.debug("path_cache store key=%r nodes=%r", key, [n.data for n in nodes])

        return nodes

    def eval_path_values(self, path: PathNode, ctx: Context, node: Node) -> Collection[Any]:
        """Membership keys (``leafref_member``) of the nodes *path* selects, for leafref checks.

        An absolute cacheable path stores its value set next to its node-set in
        ctx.path_cache, so it is built once per run. Any other path is evaluated
        from *node* every time.
        """
        nodes = self.eval_path(path, ctx, node)
        path_cache = ctx.path_cache
        if path_cache is None or not path.is_cacheable:
            return _value_set(nodes)
        key = (_path_cache_key(path), "values")
        values = path_cache.get(key)
        if values is None:
            values = path_cache[key] = _value_set(nodes)
        return values

    def _eval_path_inner(
        self, path: PathNode, ctx: Context, node: Node
    ) -> list[Node]:
        """Evaluate path without cache. Returns nodes."""
        return self._eval_segments(path, ctx, [ctx.root if path.is_absolute else node])

    def _eval_segments(self, path: PathNode, ctx: Context, nodes: list[Node]) -> list[Node]:
        segments = iter(path.segments)
        for seg in segments:
            if not seg.step:
                nodes = self._step_descendant(nodes, ctx, next(segments))
                continue
            if seg.step == ".":
                pass
            elif seg.step == "..":
                nodes = [n.parent for n in nodes if n.parent is not None]
            elif seg.is_wildcard:
                if seg.step != "*" and seg.module is None:
                    raise XPathSyntaxError(
                        f"Prefix of {seg.step!r} is not bound to a module",
                        expression=path.to_string(),
                    )
                next_nodes = []
                for n in nodes:
                    next_nodes.extend(self._step_wildcard(n, ctx, seg.module))
                nodes = next_nodes
            else:
                next_nodes = []
                for n in nodes:
                    next_nodes.extend(self._step_named(n, ctx, seg))
                nodes = next_nodes

            if seg.predicate is not None:
                nodes = self._apply_predicate(nodes, seg.predicate, ctx)

        return nodes

    def _step_descendant(self, nodes: list[Node], ctx: Context, seg: PathSegment) -> list[Node]:
        """Apply the step after // to each descendant-or-self context."""
        from ..encoding.rfc7951 import defining_module_name

        root_schema = ctx.root.schema
        root_module = root_schema.name if isinstance(root_schema, YangModule) else ""
        result: dict[Node, None] = {}

        def root_key(node: Node) -> int:
            # Child steps can wrap the same object in distinct cursors.
            return id(node.data) if isinstance(node.data, dict) else id(node)

        roots = {root_key(node): node for node in nodes}
        if seg.is_wildcard and seg.step != "*" and seg.module is None:
            raise XPathSyntaxError(f"Prefix of {seg.step!r} is not bound to a module")

        def filtered(candidates: list[Node]) -> list[Node]:
            return candidates if seg.predicate is None else self._apply_predicate(candidates, seg.predicate, ctx)

        def visit(node: Node) -> None:
            children = self._step_wildcard(node, ctx, None)
            selected: set[Node] = set()
            if seg.step in (".", ".."):
                candidate = node if seg.step == "." else node.parent
                if candidate is not None and filtered([candidate]):
                    result[candidate] = None
            else:
                if seg.is_wildcard:
                    matches = [child for child in children if seg.module is None
                               or defining_module_name(child.schema, root_module) == seg.module]
                else:
                    module = seg.module or seg.prefix
                    schema = (SchemaNav.child(node.schema, seg.step) if module is None else
                              SchemaNav.child_in_module(node.schema, seg.local, module, root_module))
                    matches = [child for child in children if child.schema is schema]
                # A predicate such as //entry[1] is evaluated for each parent.
                selected.update(filtered(matches))
            for child in children:
                if child in selected:
                    result[child] = None
                visit(child)

        for node in roots.values():
            parent = node.parent
            while parent is not None and root_key(parent) not in roots:
                parent = parent.parent
            if parent is None:
                visit(node)
        return list(result)

    def _step_wildcard(
        self, node: Node, ctx: Context, module: Optional[str]
    ) -> list[Node]:
        """``*`` / ``prefix:*``: every data-node child present in the instance (or by default).

        With *module* set, only children that module defines (RFC 7951 namespace of the
        child, so nodes augmented in by another module are included only for that module).
        """
        from ..encoding.rfc7951 import defining_module_name, instance_member_lookup

        data = node.data
        if isinstance(data, list) and (
            SchemaNav.is_list(node.schema) or SchemaNav.is_leaf_list(node.schema)
        ):
            return [
                n
                for item in data
                for n in self._step_wildcard(node.step(item, node.schema), ctx, module)
            ]
        if not isinstance(data, dict):
            return []

        root_schema = ctx.root.schema
        root_module = root_schema.name if isinstance(root_schema, YangModule) else ""
        parent_module = self._encoding_module(node, root_module)
        result: list[Node] = []
        for child in SchemaNav.data_children(node.schema):
            if module is not None and defining_module_name(child, root_module) != module:
                continue
            val, key = instance_member_lookup(data, child, parent_module)
            if key is None:
                val = SchemaNav.default(child)
            elif val is None:
                val = True
            if val is None:
                continue
            if SchemaNav.is_list(child) or SchemaNav.is_leaf_list(child):
                items = val if isinstance(val, list) else [val]
                result.extend(node.step(item, child) for item in items)
            else:
                result.append(node.step(val, child))
        return result

    def _step_named(self, node: Node, ctx: Context, seg: Any) -> list[Node]:
        """Step to the child named by *seg*.

        An unprefixed step matches the local name. A ``prefix:name`` step matches only a
        child that module defines (``seg.module``, bound when the module was loaded); an
        unbound prefix, as in an RFC 7951 ``instance-identifier`` value, is a module name
        (RFC 7951 §6.11). The data member is the child's RFC 7951 name under its parent node.
        """
        from ..encoding.rfc7951 import member_keys_cached

        root_schema = ctx.root.schema
        root_module = root_schema.name if isinstance(root_schema, YangModule) else ""
        prefix = seg.prefix
        if prefix is None:
            return self._step(node, seg.step, root_module)
        module = seg.module if seg.module is not None else prefix
        data = node.data
        if isinstance(data, list) and (SchemaNav.is_list(node.schema) or SchemaNav.is_leaf_list(node.schema)):
            return [n for item in data for n in self._step_named(node.step(item, node.schema), ctx, seg)]
        schema_child = SchemaNav.child_in_module(node.schema, seg.local, module, root_module)
        if schema_child is None:
            return []
        parent_module = self._encoding_module(node, root_module)
        return self._step_child(node, next(iter(member_keys_cached(schema_child, parent_module))), schema_child)

    def _step(self, node: Node, key: str, root_module: Optional[str] = None) -> list[Node]:
        """
        Step from node into child named key.
        List expansion is determined by schema type (YangListStmt / YangLeafListStmt).
        When current node is a list (data is list), expand to entries then step key from each.
        """
        data = node.data
        if isinstance(data, list) and (
            SchemaNav.is_list(node.schema) or SchemaNav.is_leaf_list(node.schema)
        ):
            # At a list node; expand to list entries and step key from each
            return [
                n
                for item in data
                for n in self._step(node.step(item, node.schema), key, root_module)
            ]

        schema_child = SchemaNav.child(node.schema, key)
        if schema_child is not None and root_module is not None:
            from ..encoding.rfc7951 import member_keys_cached

            keys = member_keys_cached(schema_child, self._encoding_module(node, root_module))
            if keys and key not in keys:
                key = next(iter(keys))
        return self._step_child(node, key, schema_child)

    def _encoding_module(self, node: Node, root_module: str) -> str:
        """Module that names this node's children in the canonical tree (RFC 7951 §4).

        A node an augment added belongs to the augmenting module. A node with no
        ``defining_module`` belongs to the same module as its parent data node.
        """
        explicit = getattr(node.schema, "defining_module", None)
        if isinstance(explicit, str) and explicit:
            return explicit
        if node.parent is not None:
            return self._encoding_module(node.parent, root_module)
        return root_module

    def _step_child(self, node: Node, key: str, schema_child: Any) -> list[Node]:
        data = node.data
        if isinstance(data, dict):
            if key in data:
                val = data[key]
                if val is None:
                    val = True  # presence container / empty leaf
            else:
                val = SchemaNav.default(schema_child)
        else:
            val = None

        if val is None:
            return []

        if SchemaNav.is_list(schema_child) or SchemaNav.is_leaf_list(schema_child):
            if isinstance(val, list):
                result = [node.step(item, schema_child) for item in val]
            else:
                result = [node.step(val, schema_child)]
        else:
            result = [node.step(val, schema_child)]
        return result

    def _apply_predicate(
        self,
        nodes: list[Node],
        predicate: ASTNode,
        ctx: Context,
    ) -> list[Node]:
        """Filter nodes by predicate. Returns results."""
        if not nodes:
            return []
        if logger.isEnabledFor(logging.DEBUG):
            logger.debug(
                "_apply_predicate: %d node(s), predicate=%s",
                len(nodes),
                getattr(predicate, "to_string", lambda: repr(predicate))(),
            )
        results: list[Node] = []
        for i, n in enumerate(nodes):
            val = self._eval_inner(predicate, ctx, n)
            keep = False
            if isinstance(val, (int, float)) and not isinstance(val, bool):
                if int(val) == i + 1:
                    keep = True
            elif yang_bool(val):
                keep = True
            if logger.isEnabledFor(logging.DEBUG):
                logger.debug("  predicate[%d] val=%r keep=%s", i, val, keep)
            if keep:
                results.append(n)
        if logger.isEnabledFor(logging.DEBUG):
            logger.debug("_apply_predicate: %d -> %d result(s)", len(nodes), len(results))
        return results

    # ------------------------------------------------------------------
    # Binary operators
    # ------------------------------------------------------------------

    def eval_binary(self, ast: BinaryOpNode, ctx: Context, node: Node) -> Any:
        return self._eval_binary_inner(ast, ctx, node)

    def _eval_binary_inner(
        self, ast: BinaryOpNode, ctx: Context, node: Node
    ) -> Any:
        op = ast.operator

        if op == "or":
            left = self._eval_inner(ast.left, ctx, node)
            if yang_bool(left):
                return True
            return yang_bool(self._eval_inner(ast.right, ctx, node))

        if op == "and":
            left = self._eval_inner(ast.left, ctx, node)
            if not yang_bool(left):
                return False
            return yang_bool(self._eval_inner(ast.right, ctx, node))

        if op == "/":
            return self._eval_composition_inner(ast, ctx, node)

        left = self._eval_inner(ast.left, ctx, node)
        right = self._eval_inner(ast.right, ctx, node)
        handler = _BINARY_OP_HANDLERS.get(op)
        return handler(left, right) if handler is not None else None

    def _eval_composition_inner(
        self, ast: BinaryOpNode, ctx: Context, node: Node
    ) -> list[Node]:
        """Path composition: left/right. Returns nodes."""
        left = self._eval_inner(ast.left, ctx, node)
        left_nodes: list[Node] = (
            list(left)
            if is_nodeset(left)
            else [left]
            if isinstance(left, Node)
            else []
        )
        right = ast.right
        if isinstance(right, PathNode) and right.segments and not right.segments[0].step:
            return self._eval_segments(right, ctx, left_nodes)

        results: list[Node] = []
        for n in left_nodes:
            r = self._eval_inner(ast.right, ctx, n)
            if is_nodeset(r):
                results.extend(r)
            elif isinstance(r, Node):
                results.append(r)
        if logger.isEnabledFor(logging.DEBUG) and not results:
            right_repr = getattr(ast.right, "to_string", None)
            right_str = (right_repr() if callable(right_repr) else None) or type(ast.right).__name__
            logger.debug(
                "path composition produced empty result: left_nodes=%d right=%s node_chain=%s",
                len(left_nodes),
                right_str,
                node_chain(node),
            )
        return results

    # ------------------------------------------------------------------
    # Functions
    # ------------------------------------------------------------------

    def eval_function(
        self, ast: FunctionCallNode, ctx: Context, node: Node
    ) -> Any:
        return self._eval_function_inner(ast, ctx, node)

    def _eval_function_inner(
        self, ast: FunctionCallNode, ctx: Context, node: Node
    ) -> Any:
        fn = FUNCTIONS.get(ast.name.lower())
        if fn is None:
            raise unknown_function_error(ast.name)
        return fn(self, ast, ctx, node)


def _ast_key(node: Any) -> str:
    if isinstance(node, PathNode):
        return _path_cache_key(node)
    if isinstance(node, BinaryOpNode):
        return f"({_ast_key(node.left)} {node.operator} {_ast_key(node.right)})"
    if isinstance(node, FunctionCallNode):
        return f"{node.name}({', '.join(_ast_key(arg) for arg in node.args)})"
    if isinstance(node, LiteralNode):
        return repr(node.value)
    return repr(node)


def _path_cache_key(path: PathNode) -> str:
    """Path text plus each step's bound module and predicate.

    The same text binds different modules in different modules, and ``to_string`` omits
    predicates, so neither may share a cache entry.
    """
    key = getattr(path, "_cache_key", None)
    if key is None:
        steps = []
        for seg in path.segments:
            step = seg.step if seg.module is None else f"{seg.step}@{seg.module}"
            if seg.predicate is not None:
                step += f"[{_ast_key(seg.predicate)}]"
            steps.append(step)
        key = ("/" if path.is_absolute else "") + "/".join(steps)
        path._cache_key = key  # type: ignore[attr-defined]
    return key
