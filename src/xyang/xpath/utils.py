"""
Utilities for xpath: YANG boolean coercion, node-set helpers, comparisons.
"""

from typing import Any, Optional

from ..types.registry import BOOLEAN, DECIMAL_TYPE_NAMES, YANG_INTEGER_NAMES
from .node import Node

# Built-in YANG type names that need default value coercion for XPath comparison
_YANG_BOOL_TYPE = BOOLEAN
_YANG_INT_TYPES = YANG_INTEGER_NAMES
_YANG_FLOAT_TYPES = DECIMAL_TYPE_NAMES


def coerce_default_value(value: Any, type_name: Optional[str]) -> Any:
    """
    Coerce a schema default value to the Python type that matches the YANG type,
    so path comparisons (e.g. /path/leaf = false()) evaluate correctly when the leaf is defaulted.

    Returns the value unchanged if type_name is None or not a built-in type (e.g. typedef).
    """
    if value is None or type_name is None:
        return value
    if type_name == _YANG_BOOL_TYPE:
        if value in (True, "true"):
            return True
        if value in (False, "false"):
            return False
    if type_name in _YANG_INT_TYPES:
        if isinstance(value, int):
            return value
        try:
            return int(value)
        except (TypeError, ValueError):
            pass
    if type_name in _YANG_FLOAT_TYPES:
        if isinstance(value, (int, float)):
            return float(value)
        try:
            return float(value)
        except (TypeError, ValueError):
            pass
    return value


def yang_bool(val: Any) -> bool:
    """YANG boolean coercion."""
    if isinstance(val, list):
        return len(val) > 0
    if isinstance(val, bool):
        return val
    if isinstance(val, (int, float)):
        return val != 0
    if isinstance(val, str):
        return val != ""
    return val is not None


def node_set_values(val: Any) -> list[Any]:
    """Extract scalar data values from a node-set (list of Node), single Node, or scalar."""
    if isinstance(val, list):
        return [n.data if isinstance(n, Node) else n for n in val]
    if isinstance(val, Node):
        return [val.data]
    return [] if val is None else [val]


def first_value(val: Any) -> Any:
    """First value from node-set or scalar."""
    vs = node_set_values(val)
    return vs[0] if vs else None


def is_nodeset(val: Any) -> bool:
    """True if val is a node-set (list of Node)."""
    return isinstance(val, list) and (not val or isinstance(val[0], Node))


def node_chain(n: Optional[Node], max_steps: int = 20) -> str:
    """Format node chain from node up to root for debug (node.data repr per step)."""
    parts: list[str] = []
    cur: Optional[Node] = n
    while cur is not None and len(parts) < max_steps:
        data = cur.data
        if isinstance(data, dict):
            keys = sorted(data.keys())[:5]
            parts.append(f"dict({keys!r})")
        elif isinstance(data, list):
            parts.append(f"list(len={len(data)})")
        else:
            parts.append(repr(data))
        cur = cur.parent
    return " <- ".join(reversed(parts))


def coerce_pair(l: Any, r: Any):
    """Coerce left/right for comparison (bool, numeric, or string)."""
    if isinstance(l, bool) or isinstance(r, bool):
        return yang_bool(l), yang_bool(r)
    if isinstance(l, (int, float)) and isinstance(r, (int, float)):
        return float(l), float(r)
    try:
        return float(l), float(r)
    except (TypeError, ValueError):
        return str(l).strip(), str(r).strip()


def _comparison_values(right: Any) -> list[Any]:
    """Right-hand side values: node-set, XPath 2.0 value list (tuple), or single scalar."""
    if isinstance(right, (list, tuple)) and (not right or not isinstance(right[0], Node)):
        return list(right)
    return node_set_values(right)


def compare_eq(left: Any, right: Any) -> bool:
    """XPath equality: node-set vs scalar or value list (tuple); type coercion."""
    lv = node_set_values(left)
    rv = _comparison_values(right)
    if not lv or not rv:
        return not lv and not rv
    left_is_node = is_nodeset(left) or isinstance(left, Node)
    right_is_node = is_nodeset(right) or isinstance(right, Node)
    for l in lv:
        for r in rv:
            if l is None and r is None:
                return True
            if l is None or r is None:
                continue
            # A boolean leaf has a canonical string value for XPath string comparisons.
            if left_is_node and isinstance(l, bool) and isinstance(r, str):
                if ("true" if l else "false") == r:
                    return True
                continue
            if right_is_node and isinstance(r, bool) and isinstance(l, str):
                if l == ("true" if r else "false"):
                    return True
                continue
            cl, cr = coerce_pair(l, r)
            if cl == cr:
                return True
    return False


def compare_lt(left: Any, right: Any) -> bool:
    """XPath less-than: any pair satisfies <."""
    for l in node_set_values(left):
        for r in node_set_values(right):
            try:
                cl, cr = coerce_pair(l, r)
                if cl < cr:
                    return True
            except TypeError:
                pass
    return False


def compare_gt(left: Any, right: Any) -> bool:
    """XPath greater-than: any pair satisfies >."""
    for l in node_set_values(left):
        for r in node_set_values(right):
            try:
                cl, cr = coerce_pair(l, r)
                if cl > cr:
                    return True
            except TypeError:
                pass
    return False
