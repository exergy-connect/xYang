"""Deterministic source constants from validated datastore instances.

The CLI validates before calling this module. Unsupported schema constructs are
errors; conditional nodes and defaults are emitted only when their ``when`` holds.
"""
from __future__ import annotations

import re
from decimal import Decimal
from dataclasses import dataclass
from typing import Any

from .ast import (YangContainerStmt, YangLeafStmt, YangLeafListStmt, YangListStmt,
                  YangChoiceStmt, YangCaseStmt, YangAnydataStmt, YangAnyxmlStmt,
                  YangNotificationStmt, YangInputStmt, YangOutputStmt)
from .encoding.instance import iter_instance, project_instance
from .encoding.rfc7951 import instance_member_lookup, defining_module_name
from .module import resolve_typedef
from .validator.type_checker import TypeChecker
from .xpath.node import Context, Node
from .xpath.evaluator import XPathEvaluator
from .xpath.utils import yang_bool
from .validator.if_feature_eval import build_enabled_features_map, stmt_if_features_satisfied


@dataclass
class Constant:
    path: tuple[str, ...]
    kind: str
    value: Any
    array: bool = False


def _type(module: Any, stmt: Any) -> tuple[str, Any]:
    t = stmt.type
    default = None
    seen = set()
    while t is not None:
        if id(t) in seen:
            raise ValueError(f"cyclic config type: {stmt.name}")
        seen.add(id(t))
        td, _ = resolve_typedef(t, module)
        if td is None:
            return t.name, default
        if default is None:
            default = td.default
        t = td.type
    raise ValueError(f"missing config type: {stmt.name}")


def config_constants(module: Any, data: Any, *, native_json: bool = False,
                     features: Any = None) -> list[Constant]:
    """Resolve explicit values and schema defaults without changing the input."""
    projected, _ = project_instance(list(iter_instance(data, module, native_json=native_json)), module.name)
    enabled = build_enabled_features_map(module, features)
    checker = TypeChecker()
    checker.bind_features(module, enabled)
    root = Node(projected, module, None)
    evaluator = XPathEvaluator()
    out: list[Constant] = []

    def active(stmt: Any) -> bool:
        return stmt_if_features_satisfied(getattr(stmt, "if_features", []), module, enabled,
                                         getattr(stmt, "included_from", None))

    def when_active(stmt: Any, parent_node: Node, current_node: Node, here: tuple[str, ...], present: bool) -> bool:
        when = getattr(stmt, "when", None)
        if when is None:
            return True
        node = parent_node if getattr(when, "evaluate_with_parent_context", False) else current_node
        try:
            allowed = yang_bool(evaluator.eval(when.ast, Context(node, root), node))
        except Exception as exc:
            raise ValueError(f"/{'/'.join(here)}: error evaluating when expression") from exc
        if not allowed and present:
            raise ValueError(f"/{'/'.join(here)}: node is not allowed by when condition")
        return allowed

    def children(schema: Any, obj: dict, parent_module: str, parent_node: Node) -> list[Any]:
        result = []
        statements = schema.statements
        for stmt in statements:
            if not active(stmt):
                continue
            if isinstance(stmt, YangChoiceStmt):
                cases = stmt.cases
                selected = [case for case in cases if any(
                    instance_member_lookup(obj, child, parent_module)[1] is not None
                    for child in children(case, obj, parent_module, parent_node))]
                if getattr(stmt, "when", None) is not None and not when_active(
                        stmt, parent_node, parent_node, (stmt.name,), bool(selected)):
                    continue
                if not selected:
                    selected = [case for case in cases if case.name == stmt.default]
                for case in selected:
                    has_data = any(
                        instance_member_lookup(obj, child, parent_module)[1] is not None
                        for child in children(case, obj, parent_module, parent_node))
                    if active(case) and when_active(case, parent_node, parent_node, (case.name,), has_data):
                        result.extend(children(case, obj, parent_module, parent_node))
            elif isinstance(stmt, YangCaseStmt):
                result.extend(children(stmt, obj, parent_module, parent_node))
            elif isinstance(stmt, (YangNotificationStmt, YangInputStmt, YangOutputStmt)):
                continue
            elif isinstance(stmt, (YangContainerStmt, YangListStmt, YangLeafStmt,
                                   YangLeafListStmt, YangAnydataStmt, YangAnyxmlStmt)):
                result.append(stmt)
        return result

    def walk(schema: Any, obj: dict, path: tuple[str, ...], parent_module: str, parent_node: Node) -> None:
        statements = children(schema, obj, parent_module, parent_node)
        recognized = {instance_member_lookup(obj, stmt, parent_module)[1] for stmt in statements}
        unknown = set(obj) - recognized
        if unknown:
            raise ValueError(f"/{'/'.join(path)}: unsupported config members: {sorted(unknown)}")
        for stmt in statements:
            owner = defining_module_name(stmt, parent_module)
            name = stmt.name if owner == parent_module else f"{owner}:{stmt.name}"
            here = (*path, name)
            value, key = instance_member_lookup(obj, stmt, parent_module)
            current_node = Node(value if key is not None else None, stmt, parent_node)
            if isinstance(stmt, YangListStmt) and key is not None:
                for entry in value:
                    if not when_active(stmt, parent_node, Node(entry, stmt, parent_node), here, True):
                        raise ValueError(f"/{'/'.join(here)}: list entry is not allowed by when condition")
            elif not when_active(stmt, parent_node, current_node, here, key is not None):
                continue
            if isinstance(stmt, YangContainerStmt):
                if key is not None and stmt.presence is not None:
                    out.append(Constant((*here, "present"), "boolean", True))
                if key is not None or stmt.presence is None:
                    walk(stmt, value if key is not None else {}, here, owner, current_node)
                continue
            if isinstance(stmt, YangListStmt):
                if key is not None:
                    out.append(Constant((*here, "count"), "uint64", len(value)))
                    for i, entry in enumerate(value):
                        walk(stmt, entry, (*here, f"item_{i}"), owner, Node(entry, stmt, parent_node))
                continue
            if isinstance(stmt, (YangAnydataStmt, YangAnyxmlStmt)):
                if key is not None:
                    raise ValueError(f"/{'/'.join(here)}: unsupported config node")
                continue
            kind, inherited = _type(module, stmt)
            array = isinstance(stmt, YangLeafListStmt)
            from_default = False
            if key is None or (array and not value):
                defaults = (stmt.defaults or ([inherited] if inherited is not None else [])) if array else (
                    stmt.default if stmt.default is not None else inherited)
                if defaults is not None and (not array or (defaults and (stmt.min_elements or 0) == 0)):
                    value = defaults
                    from_default = True
                elif key is None:
                    continue
            supported = re.fullmatch(r"u?int(8|16|32|64)", kind) or kind in (
                "boolean", "string", "enumeration", "identityref", "bits", "binary", "decimal64", "empty")
            if not supported:
                raise ValueError(f"/{'/'.join(here)}: unsupported config type {kind}")
            def decode(v: Any) -> Any:
                if re.fullmatch(r"u?int(8|16|32|64)", kind):
                    return int(v)
                if kind == "boolean":
                    if v not in (True, False, "true", "false"):
                        raise ValueError(f"/{'/'.join(here)}: invalid boolean default {v!r}")
                    return v is True or v == "true"
                if kind == "empty":
                    return True
                return str(v)
            decoded = [decode(v) for v in value] if array else decode(value)
            if from_default:
                for item in decoded if array else [decoded]:
                    checked = Decimal(item) if kind == "decimal64" else item
                    current = Node(checked, stmt, root)
                    issues = checker.check(checked, stmt.type, "/" + "/".join(here), projected, module,
                                           Context(current, root), evaluator)
                    if issues:
                        raise ValueError(f"/{'/'.join(here)}: invalid schema default: {issues}")
            out.append(Constant(here, kind, decoded, array))
    walk(module, projected, (), module.name, root)
    return out


def _identifier(path: tuple[str, ...]) -> str:
    # A fixed prefix avoids language keywords and reserved leading underscores.
    return "config_" + "__".join(re.sub(r"[^A-Za-z0-9_]", "_", s) for s in path)


def _string(value: str, target: str) -> str:
    value.encode("utf-8")  # Reject unpaired surrogates for every target.
    if target == "rust":
        return '"' + ''.join(
            c if 32 <= ord(c) < 127 and c not in ('"', "\\") else f"\\u{{{ord(c):x}}}"
            for c in value) + '"'
    # Byte escapes preserve Unicode, control bytes, NULs, and C trigraphs.
    parts = []
    for b in value.encode("utf-8"):
        if 32 <= b < 127 and b not in (34, 92, 63):
            parts.append(chr(b))
        else:
            parts.append(f"\\{b:03o}" if target == "c" else f"\\x{b:02x}")
    return '"' + ''.join(parts) + '"'


_ZIG_KEYWORDS = frozenset("""addrspace align allowzero and anyframe anytype asm break callconv catch
comptime const continue defer else enum errdefer error export extern fn for if inline noalias
noinline nosuspend opaque or orelse packed pub resume return linksection struct suspend switch
test threadlocal try union unreachable var volatile while anyerror anyopaque bool c_int c_long c_longdouble c_longlong c_char c_short c_uint c_ulong c_ulonglong c_ushort comptime_float comptime_int f128 f16 f32 f64 f80 false isize noreturn null true type undefined usize void""".split())


def _zig_config(constants: list[Constant]) -> str:
    root: dict = {}
    for item in constants:
        branch = root
        for segment in item.path[:-1]:
            child = branch.setdefault(segment, {})
            if isinstance(child, Constant):
                raise ValueError(f"/{'/'.join(item.path)}: generated identifier collision")
            branch = child
        name = item.path[-1]
        if name in branch:
            raise ValueError(f"/{'/'.join(item.path)}: generated identifier collision")
        branch[name] = item
    lines = ["// Generated by xYang. Do not edit."]

    def render(branch: dict, depth: int) -> None:
        indent = "    " * depth
        for name, item in branch.items():
            identifier = name if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name) and name != "_" and not re.fullmatch(r"[iu][0-9]+", name) and name not in _ZIG_KEYWORDS else "@" + _string(name, "zig")
            if isinstance(item, dict):
                lines.append(f"{indent}pub const {identifier} = struct {{")
                render(item, depth + 1)
                lines.append(f"{indent}}};")
                continue
            integer = re.fullmatch(r"(u?)int(8|16|32|64)", item.kind)
            typ = (f"{'u' if integer[1] else 'i'}{integer[2]}" if integer else
                   "bool" if item.kind in ("boolean", "empty") else "[]const u8")
            def literal(value: Any) -> str:
                if integer:
                    return str(value)
                if typ == "bool":
                    return "true" if value else "false"
                return _string(value, "zig")
            if item.array:
                typ = f"[{len(item.value)}]{typ}"
                value = ".{ " + ", ".join(literal(v) for v in item.value) + " }"
            else:
                value = literal(item.value)
            lines.append(f"{indent}pub const {identifier}: {typ} = {value};")
    render(root, 0)
    return "\n".join(lines) + "\n"


def emit_config(module: Any, data: Any, target: str, **options: Any) -> str:
    """Emit source constants. decimal64 stays exact lexical text."""
    if target not in ("c", "zig", "rust"):
        raise ValueError(f"unsupported config target: {target}")
    constants = config_constants(module, data, **options)
    if target == "zig":
        return _zig_config(constants)
    lines = ["// Generated by xYang. Do not edit."]
    if target == "c":
        lines += ["#pragma once", "#include <stdbool.h>", "#include <stdint.h>", "#include <stddef.h>"]
    used = set()
    for item in constants:
        name = _identifier(item.path)
        if target == "rust":
            name = name.upper()
        if name in used:
            raise ValueError(f"/{'/'.join(item.path)}: generated identifier collision: {name}")
        used.add(name)
        integer = re.fullmatch(r"(u?)int(8|16|32|64)", item.kind)
        if integer:
            unsigned, width = integer.groups()
            typ = f"{unsigned}int{width}_t" if target == "c" else f"{'u' if unsigned else 'i'}{width}"
            def literal(v: Any) -> str:
                if target == "c":
                    macro = f"{'U' if unsigned else ''}INT{width}_C"
                    return f"(-{macro}({-(v + 1)}) - 1)" if v < 0 else f"{macro}({v})"
                return str(v)
        elif item.kind in ("boolean", "empty"):
            typ = "bool"
            def literal(v: Any) -> str:
                return "true" if v else "false"
        else:
            typ = {"c": "char *const", "zig": "[]const u8", "rust": "&str"}[target]
            def literal(v: Any) -> str:
                return _string(v, target)
        values = [literal(v) for v in item.value] if item.array else None
        if target == "c":
            if item.array:
                # C has no standard zero-length arrays. A sentinel is excluded by the count.
                lines.append(f"static const {typ} {name}[{max(1, len(values))}] = {{ {', '.join(values) if values else '0'} }};")
                count_name = name + "__count"
                if count_name in used:
                    raise ValueError(f"generated identifier collision: {count_name}")
                used.add(count_name)
                lines.append(f"static const size_t {count_name} = {len(values)};")
            else:
                lines.append(f"static const {typ} {name} = {literal(item.value)};")
        else:
            val = f"[{', '.join(values)}]" if item.array else literal(item.value)
            lines.append(f"pub const {name.upper()}: {'[' + typ + '; ' + str(len(values)) + ']' if item.array else typ} = {val};")
    return "\n".join(lines) + "\n"


def write_config(source: str, destination: str | None) -> None:
    """Replace the destination atomically only after generation succeeds."""
    import os
    import sys
    import tempfile
    from pathlib import Path
    if destination is None or destination == "-":
        sys.stdout.write(source)
        return
    path = Path(destination)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                         prefix=f".{path.name}.", delete=False) as stream:
            temporary = stream.name
            stream.write(source)
        os.replace(temporary, path)
    finally:
        if temporary is not None and os.path.exists(temporary):
            os.unlink(temporary)
