"""Extension callback registry and generic invocation application."""

from __future__ import annotations

from copy import copy
from dataclasses import dataclass
from typing import Any, Optional, Protocol, TYPE_CHECKING

from ..ast import (
    YangChoiceStmt,
    YangContainerStmt,
    YangLeafStmt,
    YangListStmt,
    YangExtensionInvocationStmt,
    YangStatement,
    YangStatementList,
)

from ..errors import YangSemanticError

if TYPE_CHECKING:
    from ..module import YangModule


@dataclass(frozen=True)
class ExtensionIdentity:
    """Fully-qualified extension identity (defining module + local extension name)."""

    module_name: str
    extension_name: str


class ExtensionApplyCallback(Protocol):
    """Apply callback for one extension identity."""

    def __call__(
        self,
        invocation: YangExtensionInvocationStmt,
        context_module: "YangModule",
    ) -> Optional[YangStatement]:
        """Return replacement stmt, or ``None`` to remove invocation."""


_APPLY_CALLBACKS: dict[ExtensionIdentity, ExtensionApplyCallback] = {}
class InstanceExtensionHandler:
    """Instance-processing behavior attached to an extension definition."""

    def normalization_rule(self, invocation: YangExtensionInvocationStmt) -> Optional[tuple[Any, Any]]:
        return None

    def normalization_clause(self, invocation: YangExtensionInvocationStmt) -> Optional[object]:
        return None

    def module_option(self, invocation: YangExtensionInvocationStmt) -> Optional[tuple[str, bool]]:
        return None


_INSTANCE_HANDLERS: dict[ExtensionIdentity, InstanceExtensionHandler] = {}


def register_instance_handler(identity: ExtensionIdentity, handler: InstanceExtensionHandler) -> None:
    """Register an extension's instance-processing behavior."""
    _INSTANCE_HANDLERS[identity] = handler


def instance_handler(statement: YangStatement) -> Optional[InstanceExtensionHandler]:
    """Resolve a parsed extension invocation to its registered behavior."""
    if not isinstance(statement, YangExtensionInvocationStmt):
        return None
    return _INSTANCE_HANDLERS.get(
        ExtensionIdentity(statement.resolved_module.name, statement.resolved_extension.name)
    )


def register_extension_apply_callback(
    identity: ExtensionIdentity,
    callback: ExtensionApplyCallback,
) -> None:
    """Register apply callback for one extension identity."""
    _APPLY_CALLBACKS[identity] = callback


def get_extension_apply_callback(identity: ExtensionIdentity) -> Optional[ExtensionApplyCallback]:
    """Return apply callback for *identity*, if one is registered."""
    return _APPLY_CALLBACKS.get(identity)


def _mandatory_default(owner: YangStatementList, inherited: bool, *, at_root: bool) -> bool:
    options = [
        stmt for stmt in owner.statements
        if isinstance(stmt, YangExtensionInvocationStmt)
        and stmt.resolved_module.name == "xyang-transform"
        and stmt.resolved_extension.name == "mandatory-by-default"
    ]
    if not options:
        return inherited
    name = "xt:mandatory-by-default"
    if not at_root and not isinstance(owner, (YangContainerStmt, YangListStmt)):
        raise YangSemanticError(f"{name} is allowed only on a module, container, or list")
    if len(options) > 1:
        raise YangSemanticError(f"duplicate {name}")
    option = options[0]
    if option.argument not in ("true", "false") or option.statements:
        raise YangSemanticError(f"{name} requires true or false and no body")
    return option.argument == "true"


def _require_child_leaves(owner: YangStatementList, children: list[YangStatement]) -> None:
    keys = (owner.key or "").split() if isinstance(owner, YangListStmt) else []
    for i, child in enumerate(children):
        if not isinstance(child, YangLeafStmt) or child.mandatory_opt_out or child.name in keys:
            continue
        if child.default is not None:
            raise YangSemanticError(
                f"xt:mandatory-by-default: leaf '{child.name}' with a default must opt out with mandatory false"
            )
        if not child.mandatory:
            required = copy(child)
            required.mandatory = True
            children[i] = required


def apply_extension_invocations(module: "YangModule", *, export_view: bool = False) -> None:
    """Walk the schema tree and apply callbacks via ``resolved_extension.apply(...)``.

    ``export_view`` is set by the native JSON generator. A foreign ``sx:augment-structure``
    is then left in the tree instead of being merged into the imported module.
    Calling this twice does not apply an invocation twice: RFC 8791 callbacks no-op
    once they have run, and a removed invocation is not in the tree.
    """
    from .rfc8791.structure_expand import (
        FOREIGN_AUGMENTS,
        FOREIGN_SLOTS,
        reset_export_view,
        set_export_view,
    )

    def walk(owner: YangStatementList, inherited: bool, *, at_root: bool) -> None:
        mandatory = _mandatory_default(owner, inherited, at_root=at_root)
        out: list[YangStatement] = []
        kept_extensions = 0
        for stmt in owner.statements:
            cur: Optional[YangStatement] = stmt
            if isinstance(stmt, YangExtensionInvocationStmt):
                if at_root:
                    stmt._rfc8791_root = True  # type: ignore[attr-defined]
                cur = stmt.resolved_extension.apply(stmt, context_module=module)
                if (
                    cur is None
                    and at_root
                    and getattr(stmt, "_rfc8791_foreign", False)
                    and not export_view
                ):
                    saved = module.extension_runtime.setdefault(FOREIGN_AUGMENTS, [])
                    if stmt not in saved:
                        saved.append(stmt)
                        module.extension_runtime.setdefault(FOREIGN_SLOTS, []).append(kept_extensions)
            if cur is None:
                continue
            if isinstance(cur, YangChoiceStmt):
                for case in cur.cases:
                    walk(case, mandatory, at_root=False)
            if hasattr(cur, "statements"):
                walk(cur, mandatory, at_root=False)  # type: ignore[arg-type]
            if at_root and isinstance(cur, YangExtensionInvocationStmt):
                kept_extensions += 1
            out.append(cur)
        if mandatory:
            _require_child_leaves(owner, out)
        owner.statements = out

    token = set_export_view(export_view)
    try:
        walk(module, False, at_root=True)
    finally:
        reset_export_view(token)


__all__ = [
    "ExtensionApplyCallback",
    "ExtensionIdentity",
    "apply_extension_invocations",
    "get_extension_apply_callback",
    "register_extension_apply_callback",
    "register_instance_handler",
    "instance_handler",
    "InstanceExtensionHandler",
]
