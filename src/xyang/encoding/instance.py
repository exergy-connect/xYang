"""Walk instance JSON as written and yield one node per schema instance node.

The input document is never modified. RFC 7951 is the default; native JSON is
opt-in (``native_json=True``). ``DocumentValidator`` consumes these nodes.
"""

from __future__ import annotations

import re
from contextlib import contextmanager
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Any, Optional
from collections.abc import Iterator

from ..ast import (
    YangAnydataStmt,
    YangAnyxmlStmt,
    YangCaseStmt,
    YangChoiceStmt,
    YangContainerStmt,
    YangInputStmt,
    YangLeafListStmt,
    YangLeafStmt,
    YangListStmt,
    YangOutputStmt,
    YangRpcStmt,
    YangStatement,
    YangTypeStmt,
)
from ..module import YangModule
from ..types.registry import (
    DECIMAL_TYPE_NAMES,
    EMPTY,
    INTEGER_TYPE_NAMES,
    NUMBER_INTEGER_NAMES,
    QUOTED_INTEGER_NAMES,
    REGISTRY,
    STRINGISH_NAMES,
)
from ..validator.type_checker import TypeChecker
from ..xpath.evaluator import XPathEvaluator
from ..xpath.node import Context, Node
from .rfc7951 import defining_module_name, member_keys_cached

_INT64 = QUOTED_INTEGER_NAMES
_DECIMAL = DECIMAL_TYPE_NAMES
_STRINGISH = STRINGISH_NAMES
_SMALL_INT = NUMBER_INTEGER_NAMES | {"integer"}
_INTEGER_KEY = INTEGER_TYPE_NAMES
_ENCODED = _INT64 | _DECIMAL | frozenset({EMPTY})
_BUILTINS = frozenset(REGISTRY) | {"number", "integer"}
_INT_TEXT = re.compile(r"-?\d+")
_DEC_TEXT = re.compile(r"-?\d+(\.\d+)?")
_NO = object()
_DATA_STMTS = (YangLeafStmt, YangLeafListStmt, YangListStmt, YangContainerStmt, YangAnydataStmt, YangAnyxmlStmt)
_checker = TypeChecker()
_evaluator = XPathEvaluator()


@dataclass
class InstanceNode:
    """One instance node. ``value`` is the decoded scalar (containers and lists use ``None``)."""

    stmt: Any
    value: Any
    pointer: str
    children: list["InstanceNode"] = field(default_factory=list)
    kind: str = ""
    errors: list[tuple[str, str]] = field(default_factory=list)
    include: bool = True
    input_key: str = ""


def _token(token: str) -> str:
    if "~" in token or "/" in token:
        return token.replace("~", "~0").replace("/", "~1")
    return token


def _join(prefix: str, token: str) -> str:
    return f"{prefix}/{_token(token)}"


def _parent_module(module: YangModule, schema: Any) -> str:
    if isinstance(schema, YangModule):
        return schema.name or module.name or ""
    return ""


def _member_key(stmt: YangStatement, parent_module: str) -> str:
    keys = member_keys_cached(stmt, parent_module)
    return next(iter(keys)) if keys else (stmt.name or "")


def _data_nodes(schema: Any) -> list[YangStatement]:
    out: list[YangStatement] = []
    if isinstance(schema, YangChoiceStmt):
        seen: set[int] = set()
        cases = list(schema.cases)
        cases.extend(s for s in schema.statements if isinstance(s, YangCaseStmt))
        for case in cases:
            if id(case) in seen:
                continue
            seen.add(id(case))
            out.extend(_data_nodes(case))
        return out
    for stmt in getattr(schema, "statements", []) or []:
        if isinstance(stmt, (YangRpcStmt, YangInputStmt, YangOutputStmt)):
            continue
        if isinstance(stmt, YangChoiceStmt):
            out.extend(_data_nodes(stmt))
            continue
        if isinstance(stmt, YangCaseStmt):
            out.extend(_data_nodes(stmt))
            continue
        if isinstance(stmt, _DATA_STMTS):
            out.append(stmt)
    return out


def _unwrap(type_stmt: Optional[YangTypeStmt], module: Optional[YangModule], seen: Optional[set] = None):
    if type_stmt is None:
        return None
    seen = set() if seen is None else seen
    marker = (id(module), type_stmt.prefix, type_stmt.name)
    if marker in seen:
        return type_stmt
    seen.add(marker)
    if type_stmt.name in _BUILTINS and not type_stmt.prefix:
        return type_stmt
    from ..module import resolve_typedef

    typedef, target = resolve_typedef(type_stmt, module)
    if typedef is not None and getattr(typedef, "type", None) is not None:
        return _unwrap(typedef.type, target, seen)
    return type_stmt


def _accepts(value: Any, type_stmt: YangTypeStmt, module: Optional[YangModule]) -> bool:
    node = Node(None, module, None)
    ctx = Context(current=node, root=node, path_cache={})
    try:
        return not _checker.check(value, type_stmt, "", None, module, ctx, _evaluator)
    except Exception:
        return False


def _is_int_text(value: Any) -> bool:
    return isinstance(value, str) and _INT_TEXT.fullmatch(value.strip()) is not None


def _is_dec_text(value: Any) -> bool:
    return isinstance(value, str) and _DEC_TEXT.fullmatch(value.strip()) is not None


def _native_number(value: Any) -> Any:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return _NO
    if isinstance(value, float):
        if not value.is_integer():
            return value
        try:
            return int(value)
        except (OverflowError, ValueError):
            return _NO
    return value


def _hint(native: bool, kind: str) -> str:
    if native:
        return f"{kind} is a JSON number in native mode; the default is RFC 7951"
    return f"{kind} is a string in RFC 7951; pass --native-json for a JSON number"


def _key_names(stmt: YangListStmt) -> list[str]:
    return [part.strip() for part in stmt.key.split()] if stmt.key else []


def _same(left: Any, right: Any) -> bool:
    if isinstance(left, bool) or isinstance(right, bool):
        return isinstance(left, bool) and isinstance(right, bool) and left == right
    if isinstance(left, Decimal) or isinstance(right, Decimal):
        try:
            return Decimal(str(left)) == Decimal(str(right))
        except (InvalidOperation, ValueError):
            return False
    return left == right


class _ExpandedObject(dict):
    """A temporary object retaining input pointers for expanded keys."""

    def __init__(self, data: dict, prefix: str):
        super().__init__(data)
        self.pointers = {key: _join(prefix, key) for key in data if isinstance(key, str)}


def _expand_dotted_object(data: dict, prefix: str) -> tuple[_ExpandedObject, Optional[tuple[str, str]]]:
    obj = data if isinstance(data, _ExpandedObject) else _ExpandedObject(data, prefix)
    result = _ExpandedObject({}, prefix)
    result.update(obj)
    result.pointers.update(obj.pointers)
    dotted = [key for key in result if isinstance(key, str) and "." in key]
    for key in dotted:
        value = result.pop(key)
        pointer = result.pointers.pop(key)
        parts = key.split(".")
        if any(not part for part in parts):
            return result, (pointer, f"invalid dotted key {key!r}")
        current = result
        for part in parts[:-1]:
            if part not in current:
                current[part] = _ExpandedObject({}, pointer)
                current.pointers[part] = pointer
            elif not isinstance(current[part], dict):
                return result, (pointer, f"dotted key {key!r} conflicts with {part!r}")
            elif not isinstance(current[part], _ExpandedObject):
                current[part] = _ExpandedObject(current[part], current.pointers[part])
            else:
                # Do not mutate an expanded object supplied by an earlier walk.
                copy = _ExpandedObject({}, pointer)
                copy.update(current[part])
                copy.pointers.update(current[part].pointers)
                current[part] = copy
            current = current[part]
        final = parts[-1]
        if final in current:
            return result, (pointer, f"dotted key {key!r} conflicts with an existing member")
        current[final] = value
        current.pointers[final] = pointer
    return result, None


class _Walk:
    """One iteration over a document. Caches are keyed by schema object id and live for one walk."""

    def __init__(self, module: YangModule, parent_module: str, native: bool) -> None:
        from ..ext.transform import NormalizationVisitor

        self.module = module
        self.parent_module = parent_module
        self.native = native
        self._nodes: dict[int, list[YangStatement]] = {}
        self._resolved: dict[tuple[int, str, bool], list[YangStatement]] = {}
        self._unwrapped: dict[int, Any] = {}
        self.normalization = NormalizationVisitor(module)

    def data_nodes(self, schema: Any) -> list[YangStatement]:
        found = self._nodes.get(id(schema))
        if found is None:
            found = _data_nodes(schema)
            self._nodes[id(schema)] = found
        return found

    def unwrap(self, type_stmt: Optional[YangTypeStmt]) -> Any:
        if type_stmt is None:
            return None
        key = id(type_stmt)
        if key in self._unwrapped:
            return self._unwrapped[key]
        eff = _unwrap(type_stmt, self.module)
        self._unwrapped[key] = eff
        return eff

    @contextmanager
    def _encoding_child(self, stmt: YangStatement):
        """Children of a data node are named relative to the module that defines it (RFC 7951 §4)."""
        saved = self.parent_module
        self.parent_module = defining_module_name(stmt, saved)
        try:
            yield
        finally:
            self.parent_module = saved

    def resolve(self, key: str, schema: Any, at_root: bool) -> list[YangStatement]:
        cache_key = (id(schema), key, at_root, self.parent_module)
        hits = self._resolved.get(cache_key)
        if hits is None:
            hits = self._resolve(key, self.data_nodes(schema), at_root)
            self._resolved[cache_key] = hits
        return hits

    def _resolve(self, key: str, children: list[YangStatement], at_root: bool) -> list[YangStatement]:
        parent_module = self.parent_module
        if self.native:
            if ":" in key:
                module_name, _, local = key.partition(":")
                if not module_name or not local:
                    return []
                return [
                    child
                    for child in children
                    if child.name == local and defining_module_name(child, parent_module) == module_name
                ]
            return [child for child in children if child.name == key]
        hits = [child for child in children if key in member_keys_cached(child, parent_module)]
        if hits or not at_root or ":" not in key:
            return hits
        module_name, _, local = key.partition(":")
        if not module_name or not local:
            return []
        return [
            child
            for child in children
            if child.name == local and defining_module_name(child, parent_module) == module_name
        ]

    def decode(self, value: Any, type_stmt: YangTypeStmt) -> Any:
        """Return the decoded value, or ``_NO`` when this JSON type is not that member's encoding."""
        eff = self.unwrap(type_stmt)
        if eff is None:
            return value
        native = self.native
        name = eff.name
        if name == "union":
            module = self.module
            for member in eff.types or []:
                decoded = self.decode(value, member)
                if decoded is _NO:
                    continue
                if _accepts(decoded, member, module):
                    return decoded
            return value
        if name == "empty":
            if native and value is None:
                return None
            if not native and isinstance(value, list) and len(value) == 1 and value[0] is None:
                return None
            if (native and isinstance(value, list) and value == [None]) or (not native and value is None):
                return _NO
            return value
        if name in _INT64:
            if native:
                number = _native_number(value)
                return number if isinstance(number, int) else _NO
            if _is_int_text(value):
                return int(value.strip())
            return _NO
        if name in _DECIMAL:
            if native:
                if isinstance(value, bool) or not isinstance(value, (int, float)):
                    return _NO
                if isinstance(value, float):
                    return Decimal(repr(value))
                return Decimal(value)
            if _is_dec_text(value):
                try:
                    return Decimal(value.strip())
                except InvalidOperation:
                    return _NO
            return _NO
        if name == "leafref" or name in _STRINGISH:
            return value
        if name == "boolean":
            if isinstance(value, bool) or value in ("true", "false"):
                return value
            return _NO
        return value

    def walk_object(self, data: dict, schema: Any, prefix: str, at_root: bool) -> list[InstanceNode]:
        nodes: list[InstanceNode] = []
        if self.normalization.expand_dotted_keys:
            data, error = _expand_dotted_object(data, prefix)
            if error is not None:
                pointer, message = error
                return [InstanceNode(stmt=None, value=None, pointer=pointer, kind="opaque",
                                     errors=[("normalize", message)], include=False)]
        claimed: set[int] = set()
        for key, raw in data.items():
            if not isinstance(key, str):
                continue
            here = data.pointers.get(key, _join(prefix, key)) if isinstance(data, _ExpandedObject) else _join(prefix, key)
            hits = self.resolve(key, schema, at_root)
            if len(hits) == 0:
                nodes.append(InstanceNode(stmt=None, value=raw, pointer=here, kind="unknown", input_key=key))
                continue
            if len(hits) > 1:
                nodes.append(
                    InstanceNode(
                        stmt=None,
                        value=None,
                        pointer=here,
                        kind="ambiguous",
                        errors=[("ambiguous-name", f"member name '{key}' matches more than one node")],
                        include=False,
                    )
                )
                continue
            stmt = hits[0]
            if id(stmt) in claimed:
                if self.normalization.expand_dotted_keys:
                    nodes.append(InstanceNode(
                        stmt=None, value=None, pointer=here, kind="ambiguous",
                        errors=[("normalize", f"member {key!r} conflicts with another spelling of the same node")],
                        include=False,
                    ))
                continue
            claimed.add(id(stmt))
            nodes.append(self.walk_node(raw, stmt, here))
        return nodes

    def walk_node(self, raw: Any, stmt: YangStatement, pointer: str) -> InstanceNode:
        if not isinstance(stmt, (YangListStmt, YangLeafListStmt)):
            raw, error = self.normalization.visit(stmt, raw)
            if error is not None:
                return InstanceNode(stmt=stmt, value=None, pointer=pointer, kind="opaque",
                                    errors=[("normalize", error)], include=False)
        if isinstance(stmt, YangLeafStmt):
            return self.walk_leaf(raw, stmt, pointer)
        if isinstance(stmt, (YangAnydataStmt, YangAnyxmlStmt)):
            return InstanceNode(stmt=stmt, value=raw, pointer=pointer, kind="anydata")
        if isinstance(stmt, YangContainerStmt):
            if not isinstance(raw, dict):
                return InstanceNode(
                    stmt=stmt,
                    value=None,
                    pointer=pointer,
                    kind="container",
                    errors=[("type", "container must be an object")],
                    include=False,
                )
            with self._encoding_child(stmt):
                children = self.walk_object(raw, stmt, pointer, False)
            return InstanceNode(
                stmt=stmt,
                value=None,
                pointer=pointer,
                kind="container",
                children=children,
            )
        if isinstance(stmt, YangListStmt):
            return self.walk_list(raw, stmt, pointer)
        if isinstance(stmt, YangLeafListStmt):
            return self.walk_leaf_list(raw, stmt, pointer)
        return InstanceNode(stmt=stmt, value=raw, pointer=pointer, kind="opaque")

    def walk_leaf(self, raw: Any, stmt: Any, pointer: str) -> InstanceNode:
        type_stmt = stmt.type
        if type_stmt is None:
            return InstanceNode(stmt=stmt, value=raw, pointer=pointer, kind="leaf")
        eff = self.unwrap(type_stmt)
        decoded = self.decode(raw, type_stmt)
        if decoded is _NO and eff is not None and eff.name in _ENCODED:
            if eff.name == "empty":
                message = (
                    "empty is null in native mode; RFC 7951 encodes empty as [null]"
                    if self.native
                    else "empty is [null] in RFC 7951; pass --native-json for null"
                )
            else:
                message = _hint(self.native, eff.name)
            return InstanceNode(
                stmt=stmt,
                value=None,
                pointer=pointer,
                kind="leaf",
                errors=[("type", message)],
                include=False,
            )
        if decoded is _NO:
            decoded = raw
        return InstanceNode(stmt=stmt, value=decoded, pointer=pointer, kind="leaf")

    def walk_leaf_list(self, raw: Any, stmt: YangLeafListStmt, pointer: str) -> InstanceNode:
        raw, error = self.normalization.visit_collection(stmt, raw)
        if error is not None:
            return InstanceNode(stmt=stmt, value=None, pointer=pointer, kind="leaf-list",
                                errors=[("normalize", error)], include=False)
        if not isinstance(raw, list):
            return InstanceNode(
                stmt=stmt,
                value=None,
                pointer=pointer,
                kind="leaf-list",
                errors=[("type", "leaf-list must be an array")],
                include=False,
            )
        items: list[InstanceNode] = []
        for index, item in enumerate(raw):
            item, error = self.normalization.visit(stmt, item)
            if error is not None:
                child = InstanceNode(stmt=stmt, value=None, pointer=f"{pointer}/{index}",
                                     kind="leaf-list-item", errors=[("normalize", error)], include=False)
            else:
                child = self.walk_leaf(item, stmt, f"{pointer}/{index}")
            child.kind = "leaf-list-item"
            items.append(child)
        return InstanceNode(stmt=stmt, value=None, pointer=pointer, kind="leaf-list", children=items)

    def convert_key(self, text: str, leaf: YangLeafStmt) -> Any:
        if leaf.type is None:
            return text
        decoded = self.decode(text if not self.native else self.key_as_native(text, leaf), leaf.type)
        if decoded is _NO:
            # Dict keys are strings. In native mode a string key converts to the key type.
            eff = self.unwrap(leaf.type)
            if eff is not None and eff.name in _INTEGER_KEY:
                if _INT_TEXT.fullmatch(text):
                    return int(text)
            if eff is not None and eff.name in _DECIMAL and _is_dec_text(text):
                return Decimal(text)
            if eff is not None and eff.name == "boolean" and text in ("true", "false"):
                return text == "true"
            if eff is not None and eff.name in _STRINGISH:
                return text
            return _NO
        return decoded

    def key_as_native(self, text: str, leaf: YangLeafStmt) -> Any:
        eff = self.unwrap(leaf.type) if leaf.type else None
        if eff is not None and eff.name in _INTEGER_KEY:
            if _INT_TEXT.fullmatch(text):
                return int(text)
            return text
        if eff is not None and eff.name in _DECIMAL and _is_dec_text(text):
            if "." in text:
                return float(text)
            return int(text)
        if eff is not None and eff.name == "boolean" and text in ("true", "false"):
            return text == "true"
        return text

    def find_named(self, schema: YangStatement, name: str) -> Optional[YangStatement]:
        for child in self.data_nodes(schema):
            if child.name == name:
                return child
        return None

    def walk_list(self, raw: Any, stmt: YangListStmt, pointer: str) -> InstanceNode:
        raw, error = self.normalization.visit_collection(stmt, raw)
        if error is not None:
            return InstanceNode(stmt=stmt, value=None, pointer=pointer, kind="list",
                                errors=[("normalize", error)], include=False)
        native = self.native
        keys = _key_names(stmt)
        entries: list[tuple[str, Any]] = []
        errors: list[tuple[str, str]] = []
        if isinstance(raw, list):
            entries = [(str(index), item) for index, item in enumerate(raw)]
            keyed = False
        elif (
            native and isinstance(raw, dict) and len(keys) == 1
            and (all(isinstance(item, dict) for item in raw.values()) or self.normalization.rules(stmt))
        ):
            entries = list(raw.items())
            keyed = True
        elif native and isinstance(raw, dict) and len(keys) != 1:
            return InstanceNode(
                stmt=stmt,
                value=None,
                pointer=pointer,
                kind="list",
                errors=[("list-encoding", "a list with more than one key must be a JSON array (--native-json)")],
                include=False,
            )
        else:
            return InstanceNode(
                stmt=stmt,
                value=None,
                pointer=pointer,
                kind="list",
                errors=[
                    ("type", "list must be an array" if not native else "list must be an array or a single-key object")
                ],
                include=False,
            )
        children: list[InstanceNode] = []
        key_leaf = self.find_named(stmt, keys[0]) if len(keys) == 1 else None
        for token, item in entries:
            entry_pointer = _join(pointer, token)
            item, error = self.normalization.visit(stmt, item)
            if error is not None:
                children.append(InstanceNode(stmt=stmt, value=None, pointer=entry_pointer, kind="entry",
                                             errors=[("normalize", error)], include=False))
                continue
            if not isinstance(item, dict):
                children.append(
                    InstanceNode(
                        stmt=stmt,
                        value=None,
                        pointer=entry_pointer,
                        kind="entry",
                        errors=[("type", "list item must be an object")],
                        include=False,
                    )
                )
                continue
            with self._encoding_child(stmt):
                body = self.walk_object(item, stmt, entry_pointer, False)
            if keyed and isinstance(key_leaf, YangLeafStmt):
                converted = self.convert_key(str(token), key_leaf)
                key_token = key_leaf.name or keys[0]
                present = next((child for child in body if child.stmt is key_leaf and child.include), None)
                key_pointer = _join(entry_pointer, key_token) if present is None else present.pointer
                if converted is _NO:
                    errors.append(("type", f"dict key '{token}' cannot be converted to the key type"))
                elif present is None:
                    body.insert(
                        0,
                        InstanceNode(stmt=key_leaf, value=converted, pointer=key_pointer, kind="leaf"),
                    )
                elif not _same(present.value, converted):
                    present.errors.append(("key-mismatch", f"key leaf does not match dict key '{token}'"))
            children.append(InstanceNode(stmt=stmt, value=None, pointer=entry_pointer, kind="entry", children=body))
        return InstanceNode(stmt=stmt, value=None, pointer=pointer, kind="list", children=children, errors=errors)

    # Canonical check: the same resolution, decoding and normalize rules as the walk above,
    # reporting where the input differs from the tree project_instance would build.

    def normalized(self, stmt: Any, raw: Any, pointer: str, out: list, collection: bool = False) -> bool:
        value, error = (self.normalization.visit_collection if collection else self.normalization.visit)(stmt, raw)
        if error is not None:
            out.append((pointer, "normalize", error))
            return False
        if value is not raw and value != raw:
            out.append((pointer, "canonical", "an xt:normalize rule changes this value; it is applied only without canonical"))
            return False
        return True

    def check_object(self, data: dict, schema: Any, prefix: str, at_root: bool, out: list) -> None:
        expand = self.normalization.expand_dotted_keys
        for key, raw in data.items():
            if not isinstance(key, str):
                continue
            here = _join(prefix, key)
            if expand and "." in key:
                out.append((here, "canonical", f"dotted key {key!r} is expanded only without canonical"))
                continue
            # Native resolution first, so a member accepted here resolves exactly as without canonical.
            hits = self.resolve(key, schema, at_root)
            if not hits:
                continue
            if len(hits) > 1:
                out.append((here, "ambiguous-name", f"member name '{key}' matches more than one node"))
                continue
            stmt = hits[0]
            spelled = _member_key(stmt, self.parent_module)
            if key != spelled:
                out.append((here, "canonical", f"member {key!r} is spelled {spelled!r} in a canonical instance"))
                continue
            self.check_node(raw, stmt, here, out)

    def check_node(self, raw: Any, stmt: YangStatement, pointer: str, out: list) -> None:
        collection = isinstance(stmt, (YangListStmt, YangLeafListStmt))
        if not self.normalized(stmt, raw, pointer, out, collection):
            return
        if isinstance(stmt, YangLeafStmt):
            node = self.walk_leaf(raw, stmt, pointer)
            out.extend((pointer, code, message) for code, message in node.errors)
        elif isinstance(stmt, YangContainerStmt):
            if not isinstance(raw, dict):
                out.append((pointer, "type", "container must be an object"))
                return
            with self._encoding_child(stmt):
                self.check_object(raw, stmt, pointer, False, out)
        elif isinstance(stmt, YangListStmt):
            if isinstance(raw, dict):
                out.append((pointer, "canonical", "a list is a JSON array in a canonical instance"))
                return
            if not isinstance(raw, list):
                out.append((pointer, "type", "list must be an array"))
                return
            for index, item in enumerate(raw):
                here = f"{pointer}/{index}"
                if not self.normalized(stmt, item, here, out):
                    continue
                if not isinstance(item, dict):
                    out.append((here, "type", "list item must be an object"))
                    continue
                with self._encoding_child(stmt):
                    self.check_object(item, stmt, here, False, out)
        elif isinstance(stmt, YangLeafListStmt):
            if not isinstance(raw, list):
                out.append((pointer, "type", "leaf-list must be an array"))
                return
            for index, item in enumerate(raw):
                here = f"{pointer}/{index}"
                if self.normalized(stmt, item, here, out):
                    out.extend((here, code, message) for code, message in self.walk_leaf(item, stmt, here).errors)


def canonical_errors(
    data: dict,
    module: YangModule,
    *,
    schema: Any = None,
    parent_module: Optional[str] = None,
    at_root: bool = True,
) -> list[tuple[str, str, str]]:
    """``(pointer, code, message)`` wherever native ``data`` is not already canonical.

    Canonical native JSON is the tree ``project_instance`` builds: every member spelled as
    in that tree (``module:name`` only where the module changes), lists as JSON arrays, no
    dotted keys left to expand, no ``xt:normalize`` rule that would change a value, and every
    leaf in its native encoding. An empty result means ``data`` can be validated as written.
    """
    root = module if schema is None else schema
    owner = _parent_module(module, root) if parent_module is None else parent_module
    walk = _Walk(module, owner, True)
    walk.normalization.prepare(root, walk.data_nodes)
    walk.normalization.root_context = lambda: (data, root)
    out: list[tuple[str, str, str]] = []
    if walk.normalized(root, data, "", out):
        walk.check_object(data, root, "", at_root, out)
    return out


def iter_instance(
    data: Any,
    module: YangModule,
    *,
    native_json: bool = False,
    schema: Any = None,
    parent_module: Optional[str] = None,
    at_root: bool = True,
    _skip_projection: bool = False,
) -> Iterator[InstanceNode]:
    """Yield a node for each top-level instance node in ``data`` as written.

    ``parent_module`` names the module whose children are unqualified under ``schema``
    (default: ``schema``'s module, or none for a non-module schema). ``at_root`` is false
    when ``data`` is the body of a container such as an rpc ``input``, whose members are
    never namespace-qualified by their own module (RFC 7951 §4).
    """
    root = module if schema is None else schema
    owner = _parent_module(module, root) if parent_module is None else parent_module
    walk = _Walk(module, owner, native_json)
    walk.normalization.prepare(root, walk.data_nodes)
    walk.normalization.skip_projection = _skip_projection
    original = data
    cached_root = None

    def root_context():
        nonlocal cached_root
        if cached_root is None:
            snapshot = list(iter_instance(original, module, native_json=native_json,
                schema=schema, parent_module=parent_module, at_root=at_root, _skip_projection=True))
            cached_root = (project_instance(snapshot, owner)[0], root)
        return cached_root

    walk.normalization.root_context = root_context
    input_was_object = isinstance(data, dict)
    data, error = walk.normalization.visit(root, data)
    if error is not None:
        yield InstanceNode(stmt=None, value=None, pointer="", kind="root",
                           errors=[("normalize", error)], include=False)
        return
    if not isinstance(data, dict):
        if input_was_object:
            yield InstanceNode(stmt=None, value=None, pointer="", kind="root",
                               errors=[("normalize", "root normalization must produce an object")], include=False)
        return
    yield from walk.walk_object(data, root, "", at_root)


def encoding_errors(nodes: list[InstanceNode]) -> list[tuple[str, str, str]]:
    """``(pointer, code, message)`` for encoding failures on ``nodes``."""
    found: list[tuple[str, str, str]] = []

    def walk(node: InstanceNode) -> None:
        for code, message in node.errors:
            found.append((node.pointer, code, message))
        for child in node.children:
            walk(child)

    for node in nodes:
        walk(node)
    return found


def project_instance(nodes: list[InstanceNode], parent_module: str) -> tuple[dict, dict[str, str]]:
    """Canonical tree the existing walker understands, plus input-pointer map.

    The caller's JSON is not used or modified. Pointers in the map address it.
    """
    mapping: dict[str, str] = {}
    member_keys: dict[int, str] = {}
    return _project_level(nodes, parent_module, "", mapping, member_keys), mapping


def _project_level(
    nodes: list[InstanceNode],
    parent_module: str,
    prefix: str,
    mapping: dict[str, str],
    member_keys: dict[int, str],
) -> dict:
    out: dict[str, Any] = {}
    for node in nodes:
        if node.kind == "unknown":
            out[node.input_key] = node.value
            mapping[_join(prefix, node.input_key)] = node.pointer
            continue
        if not node.include or node.stmt is None:
            continue
        key = member_keys.get(id(node.stmt))
        if key is None:
            key = _member_key(node.stmt, parent_module)
            member_keys[id(node.stmt)] = key
        canon = _join(prefix, key)
        mapping[canon] = node.pointer
        kind = node.kind
        if kind == "leaf" or kind == "anydata":
            out[key] = node.value
        elif kind == "container":
            out[key] = _project_level(
                node.children, defining_module_name(node.stmt, parent_module), canon, mapping, member_keys
            )
        elif kind == "list":
            rows = []
            child_module = defining_module_name(node.stmt, parent_module)
            for index, entry in enumerate(child for child in node.children if child.include):
                entry_canon = f"{canon}/{index}"
                mapping[entry_canon] = entry.pointer
                rows.append(_project_level(entry.children, child_module, entry_canon, mapping, member_keys))
            out[key] = rows
        elif kind == "leaf-list":
            values = []
            for index, item in enumerate(child for child in node.children if child.include):
                mapping[f"{canon}/{index}"] = item.pointer
                values.append(item.value)
            out[key] = values
    return out


def remap_pointer(pointer: str, mapping: dict[str, str]) -> str:
    """Rewrite a canonical walker pointer to the input pointer."""
    if not mapping or pointer in mapping:
        return mapping.get(pointer, pointer)
    parts = pointer.split("/")
    for index in range(len(parts), 1, -1):
        prefix = "/".join(parts[:index])
        if prefix in mapping:
            rest = "/".join(parts[index:])
            base = mapping[prefix]
            return f"{base}/{rest}" if rest else base
    return pointer


__all__ = [
    "InstanceNode",
    "canonical_errors",
    "encoding_errors",
    "iter_instance",
    "project_instance",
    "remap_pointer",
]


class FlatInputError(ValueError):
    def __init__(self, line: int, path: str, code: str, message: str):
        super().__init__(f"line {line}: {path}: {message}")
        self.issue = {"line": line, "path": path, "code": code, "message": message}


def _flat_key(walk: _Walk, leaf: YangStatement, token: str) -> Any:
    name = getattr(walk.unwrap(leaf.type), "name", None)
    if name in _INTEGER_KEY:
        if len(token) > 21 or not _INT_TEXT.fullmatch(token) or str(int(token)) != token:
            raise ValueError("integer list key must be in canonical decimal form")
        return token if name in ("int64", "uint64") else int(token)
    if name == "boolean":
        if token not in ("true", "false"):
            raise ValueError("boolean list key must be true or false")
        return token == "true"
    if name in ("string", "enumeration", "identityref"):
        return token
    raise ValueError(f"unsupported flat list key type {name!r}")


def _invalid_json_constant(value: str) -> None:
    raise ValueError(f"{value} is not a JSON value")


def _flat_assignments(text: str) -> Iterator[tuple[int, str, Any]]:
    import json

    for line, assignment in enumerate(text.split("\n"), 1):
        if not assignment.strip():
            continue
        path, separator, raw = assignment.partition("=")
        if not separator or any(not part or any(ord(c) < 32 for c in part) for part in path.split(".")):
            raise FlatInputError(line, path, "flat-syntax", "expected a dotted path followed by = and a JSON value")

        def unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
            obj: dict[str, Any] = {}
            for key, item in pairs:
                if key in obj:
                    raise FlatInputError(line, path, "flat-duplicate", "duplicate member in grouped assignment")
                obj[key] = item
            return obj

        try:
            value = json.loads(raw, parse_constant=_invalid_json_constant, object_pairs_hook=unique_object)
        except FlatInputError:
            raise
        except (ValueError, RecursionError) as exc:
            raise FlatInputError(line, path, "flat-syntax", "invalid JSON value") from exc

        if not isinstance(value, dict):
            yield line, path, value
            continue
        if not value:
            raise FlatInputError(line, path, "flat-path", "grouped assignment requires at least one child field")
        for key, item in value.items():
            if not key or any(c in ".=" or ord(c) < 32 for c in key) or isinstance(item, dict):
                raise FlatInputError(line, path, "flat-path", "grouped fields must be direct leaves or leaf-lists")
            yield line, f"{path}.{key}", item


def decode_flat(text: str, module: YangModule) -> tuple[dict, dict[str, int]]:
    """Decode dotted assignments to RFC-style instance data and source lines."""
    walk = _Walk(module, module.name, False)
    root: dict = {}
    lines: dict[str, int] = {}
    indexes: dict[tuple[str, str], int] = {}
    for line, path, value in _flat_assignments(text):
        parts = path.split(".")
        schema: Any = module
        obj = root
        pointer = ""
        walk.parent_module = module.name
        i = 0
        while i < len(parts):
            token = parts[i]
            hits = walk.resolve(token, schema, at_root=i == 0)
            if len(hits) != 1:
                code = "unknown-field" if not hits else "ambiguous-name"
                raise FlatInputError(line, path, code, f"cannot resolve schema member {token!r}")
            stmt = hits[0]
            name = next(iter(member_keys_cached(stmt, walk.parent_module)))
            pointer = _join(pointer, name)
            lines.setdefault(pointer, line)
            walk.parent_module = defining_module_name(stmt, walk.parent_module)
            i += 1
            if isinstance(stmt, YangListStmt):
                keys = _key_names(stmt)
                if len(keys) != 1 or i + 1 >= len(parts):
                    raise FlatInputError(line, path, "flat-path", "expected a single-key list, a key and a child field")
                leaf = walk.find_named(stmt, keys[0])
                if leaf is None:
                    raise FlatInputError(line, path, "flat-path", "cannot resolve the list key leaf")
                key_name = next(iter(member_keys_cached(leaf, walk.parent_module)))
                key = parts[i]
                rows = obj.setdefault(name, [])
                index = indexes.get((pointer, key))
                if index is None:
                    try:
                        key_value = _flat_key(walk, leaf, key)
                    except ValueError as exc:
                        raise FlatInputError(line, path, "flat-key", str(exc)) from exc
                    index = indexes[pointer, key] = len(rows)
                    rows.append({key_name: key_value})
                pointer = _join(pointer, str(index))
                lines.setdefault(pointer, line)
                lines.setdefault(_join(pointer, key_name), line)
                obj = rows[index]
                i += 1
            elif isinstance(stmt, YangContainerStmt) and i < len(parts):
                obj = obj.setdefault(name, {})
            elif isinstance(stmt, (YangLeafStmt, YangLeafListStmt)) and i == len(parts):
                if name in obj:
                    raise FlatInputError(line, path, "flat-duplicate", "field already assigned (list keys come from the path)")
                obj[name] = value
            else:
                raise FlatInputError(line, path, "flat-path", "path must end at a leaf or leaf-list")
            schema = stmt
    return root, lines


def flat_source_line(lines: dict[str, int], pointer: str) -> int | None:
    """Use the closest source path for missing children and leaf-list items."""
    while pointer and pointer not in lines:
        pointer = pointer.rpartition("/")[0]
    return lines.get(pointer)
