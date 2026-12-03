"""
XPath parser for xpath. Produces AST nodes with accept(ev, ctx, node).
"""

from __future__ import annotations

import logging
from typing import Any, Optional
from collections.abc import Callable

from ..errors import XPathSyntaxError, YangSyntaxError

from .functions import FUNCTIONS, unknown_function_error

from .tokenizer import XPathTokenizer
from .tokens import Token, TokenType

from .ast import (
    ASTNode,
    BinaryOpNode,
    FunctionCallNode,
    LiteralNode,
    PathNode,
    PathSegment,
)

logger = logging.getLogger(__name__)

_COMPARISON_OPS = {"=", "!=", "<", ">", "<=", ">="}
_ADDITIVE_OPS = {"+", "-"}


def _is_descendant_separator(token: Token) -> bool:
    return token.type == TokenType.OPERATOR and token.value == "//"


def bind_xpath_prefixes(
    node: Optional[ASTNode],
    resolve: Callable[[str], Optional[str]],
    expression: str = "",
) -> None:
    """Bind each ``prefix:name`` and ``prefix:*`` step in *node* to the module *resolve* names.

    *resolve* maps a lexical prefix to a module name in the module that wrote the
    expression (RFC 7950 §6.4.1, §7.13: a grouping's prefixes are its defining module's).
    Raises :class:`YangSyntaxError` for a prefix that is not bound there, as ``augment``
    and ``deviation`` paths do.
    """
    if isinstance(node, PathNode):
        for seg in node.segments:
            prefix = seg.prefix
            if prefix is not None:
                module = resolve(prefix)
                if module is None:
                    raise YangSyntaxError(f"xpath: unknown prefix {prefix!r} in {seg.step!r} of {expression!r}")
                seg.module = module
            if seg.predicate is not None:
                bind_xpath_prefixes(seg.predicate, resolve, expression)
        node.bound = True
        node.__dict__.pop("_cache_key", None)
    elif isinstance(node, BinaryOpNode):
        bind_xpath_prefixes(node.left, resolve, expression)
        bind_xpath_prefixes(node.right, resolve, expression)
    elif isinstance(node, FunctionCallNode):
        for arg in node.args:
            bind_xpath_prefixes(arg, resolve, expression)


def xpath_prefix_map(node: Optional[ASTNode], found: Optional[dict[str, str]] = None) -> dict[str, str]:
    """``{prefix: module}`` for every bound prefixed step in *node* (for the native JSON form)."""
    found = {} if found is None else found
    if isinstance(node, PathNode):
        for seg in node.segments:
            if seg.prefix is not None and seg.module is not None:
                found[seg.prefix] = seg.module
            if seg.predicate is not None:
                xpath_prefix_map(seg.predicate, found)
    elif isinstance(node, BinaryOpNode):
        xpath_prefix_map(node.left, found)
        xpath_prefix_map(node.right, found)
    elif isinstance(node, FunctionCallNode):
        for arg in node.args:
            xpath_prefix_map(arg, found)
    return found


class XPathParser:
    """Parser for XPath expressions producing xpath AST.

    Each _parse_* method returns (ASTNode, is_cacheable). Cacheability is propagated:
    trivial expressions (e.g. integer literal) are cacheable; binary operators are
    cacheable when both operands are; paths are cacheable when absolute and all
    predicates are cacheable (no context-dependent predicates). PathNode.is_cacheable
    is set for use by the evaluator (caching beneficial for absolute paths with
    no context-dependent predicates).
    """

    def __init__(self, expression: str):
        self.expression = expression
        tokenizer = XPathTokenizer(expression)
        self.tokens: list[Token] = tokenizer.tokenize()
        self.position = 0

    def parse(self) -> ASTNode:
        if not self.tokens or self.tokens[0].type == TokenType.EOF:
            raise XPathSyntaxError("Empty expression")
        node, _ = self._parse_expression()
        t = self._current()
        if t.type != TokenType.EOF:
            raise XPathSyntaxError(
                f"Unexpected token: {t.type.name} ({t.value!r})",
                position=t.position,
                expression=self.expression,
            )
        return node

    def parse_path(self, *, allow_predicate: bool = True) -> PathNode:
        """
        Parse the expression *strictly* as a path and return a PathNode.

        This uses the internal _parse_path() helper directly instead of the full
        expression grammar. Accepts absolute paths (``/a/b``), relative paths,
        and predicates on steps (``/a[b=1][c=2]``) when *allow_predicate* is true.
        """
        if not self.tokens or self.tokens[0].type == TokenType.EOF:
            raise XPathSyntaxError("Empty path expression")

        t = self._current()
        # Absolute path: leading '/'
        is_absolute = t.type == TokenType.SLASH
        if is_absolute:
            self._consume(TokenType.SLASH)
        # First step parsed by _parse_path (absolute or relative)
        path, _ = self._parse_path(
            is_absolute=is_absolute, allow_predicate=allow_predicate
        )

        # Ensure we've consumed the entire input
        if self._current().type != TokenType.EOF:
            t = self._current()
            raise XPathSyntaxError(
                f"Unexpected token after path: {t.type.name} ({t.value!r})",
                position=t.position,
                expression=self.expression,
            )
        for seg in path.segments:
            if not seg.step:
                raise XPathSyntaxError("Descendant steps are not allowed in a schema path", expression=self.expression)
            if seg.is_wildcard:
                raise XPathSyntaxError(
                    f"Wildcard {seg.step!r} is not allowed in a schema path",
                    expression=self.expression,
                )
        return path

    def _current(self) -> Token:
        if self.position < len(self.tokens):
            return self.tokens[self.position]
        return Token(TokenType.EOF, "", 0)

    def _consume(
        self,
        expected_type: Optional[TokenType] = None,
    ) -> Token:
        t = self._current()
        if expected_type and t.type != expected_type:
            raise XPathSyntaxError(
                f"Expected {expected_type.name}, got {t.type.name} ({t.value!r})",
                position=t.position,
                expression=self.expression,
            )
        self.position += 1
        return t

    def _is_keyword(self, keyword: str) -> bool:
        t = self._current()
        return t.type == TokenType.IDENTIFIER and t.value.lower() == keyword.lower()

    def _parse_expression(self) -> tuple[ASTNode, bool]:
        return self._parse_logical_or()

    def _parse_logical_or(self) -> tuple[ASTNode, bool]:
        left, cacheable = self._parse_logical_and()
        while self._is_keyword("or"):
            self._consume()
            right, rc = self._parse_logical_and()
            left = BinaryOpNode(left, "or", right)
            cacheable = cacheable and rc
        return left, cacheable

    def _parse_logical_and(self) -> tuple[ASTNode, bool]:
        left, cacheable = self._parse_comparison()
        while self._is_keyword("and"):
            self._consume()
            right, rc = self._parse_comparison()
            left = BinaryOpNode(left, "and", right)
            cacheable = cacheable and rc
        return left, cacheable

    def _parse_comparison(self) -> tuple[ASTNode, bool]:
        left, cacheable = self._parse_additive()
        t = self._current()
        if t.type == TokenType.OPERATOR and t.value in _COMPARISON_OPS:
            op = self._consume().value
            right, rc = self._parse_additive()
            return BinaryOpNode(left, op, right), cacheable and rc
        return left, cacheable

    def _parse_additive(self) -> tuple[ASTNode, bool]:
        left, cacheable = self._parse_multiplicative()
        while True:
            t = self._current()
            if t.type == TokenType.OPERATOR and t.value in _ADDITIVE_OPS:
                op = self._consume().value
                right, rc = self._parse_multiplicative()
                left = BinaryOpNode(left, op, right)
                cacheable = cacheable and rc
            else:
                break
        return left, cacheable

    def _parse_multiplicative(self) -> tuple[ASTNode, bool]:
        left, cacheable = self._parse_unary()
        while True:
            t = self._current()
            if t.type == TokenType.SLASH or _is_descendant_separator(t):
                self._consume()
                right, rc = self._parse_path(is_absolute=False, leading_descendant=t.value == "//")
                left = BinaryOpNode(left, "/", right)
                cacheable = cacheable and rc
            elif t.type == TokenType.OPERATOR and t.value == "*":
                self._consume()
                right, rc = self._parse_unary()
                left = BinaryOpNode(left, "*", right)
                cacheable = cacheable and rc
            elif self._is_keyword("div") or self._is_keyword("mod"):
                # XPath 1.0 §3.7: div/mod after an operand are multiplicative operators.
                op = self._consume().value.lower()
                right, rc = self._parse_unary()
                left = BinaryOpNode(left, op, right)
                cacheable = cacheable and rc
            else:
                break
        return left, cacheable

    def _parse_unary(self) -> tuple[ASTNode, bool]:
        t = self._current()
        if t.type == TokenType.OPERATOR and t.value == "-":
            self._consume()
            operand, _ = self._parse_unary()
            return BinaryOpNode(LiteralNode(0), "-", operand), False
        if t.type == TokenType.OPERATOR and t.value == "+":
            self._consume()
            return self._parse_unary()
        if self._is_keyword("not"):
            self._consume()
            self._consume(TokenType.PAREN_OPEN)
            operand, _ = self._parse_expression()
            self._consume(TokenType.PAREN_CLOSE)
            return FunctionCallNode("not", [operand]), False
        return self._parse_primary()

    def _parse_primary(self) -> tuple[ASTNode, bool]:
        t = self._current()
        if t.type == TokenType.STRING:
            value = self._consume().value
            return LiteralNode(value), False
        if t.type == TokenType.NUMBER:
            raw = self._consume().value
            try:
                value = float(raw) if "." in raw else int(raw)
            except ValueError:
                raise XPathSyntaxError(
                    f"Invalid number: {raw}",
                    position=t.position,
                    expression=self.expression,
                )
            return LiteralNode(value), isinstance(value, int)
        if t.type == TokenType.IDENTIFIER:
            if self._is_keyword("true"):
                self._consume()
                if self._current().type == TokenType.PAREN_OPEN:
                    self._consume(TokenType.PAREN_OPEN)
                    self._consume(TokenType.PAREN_CLOSE)
                return LiteralNode(True), False
            if self._is_keyword("false"):
                self._consume()
                if self._current().type == TokenType.PAREN_OPEN:
                    self._consume(TokenType.PAREN_OPEN)
                    self._consume(TokenType.PAREN_CLOSE)
                return LiteralNode(False), False
            if (
                self.position + 1 < len(self.tokens)
                and self.tokens[self.position + 1].type == TokenType.PAREN_OPEN
            ):
                return self._parse_function_call()
            return self._parse_path(is_absolute=False)
        if t.type == TokenType.DOT:
            self._consume()
            if self._current().type == TokenType.PAREN_OPEN:
                self._consume(TokenType.PAREN_OPEN)
                self._consume(TokenType.PAREN_CLOSE)
                return FunctionCallNode("current", []), False
            return self._parse_path(is_absolute=False, first_step=".")
        if t.type == TokenType.DOTDOT:
            return self._parse_path(is_absolute=False)
        if t.type == TokenType.SLASH or _is_descendant_separator(t):
            self._consume()
            return self._parse_path(is_absolute=True, leading_descendant=t.value == "//")
        if t.type == TokenType.PAREN_OPEN:
            self._consume(TokenType.PAREN_OPEN)
            # XPath 2.0 value list: ( 'a', 'b', 'c' ) when first token is string/number.
            # A leading literal that is not a list, such as (1 >= ../a), is the left
            # operand of the parenthesized expression. Restore it and parse that expression.
            peek = self._current()
            if peek.type in (TokenType.STRING, TokenType.NUMBER):
                mark = self.position
                first, _ = self._parse_primary()
                if isinstance(first, LiteralNode) and self._current().type == TokenType.COMMA:
                    values: list[Any] = [first.value]
                    while self._current().type == TokenType.COMMA:
                        self._consume(TokenType.COMMA)
                        next_node, _ = self._parse_primary()
                        if not isinstance(next_node, LiteralNode):
                            raise XPathSyntaxError(
                                "Value list may only contain literals (string or number)",
                                position=self._current().position,
                                expression=self.expression,
                            )
                        values.append(next_node.value)
                    self._consume(TokenType.PAREN_CLOSE)
                    return LiteralNode(tuple(values)), False
                if self._current().type == TokenType.PAREN_CLOSE:
                    self._consume(TokenType.PAREN_CLOSE)
                    return first, isinstance(first.value, int) if isinstance(first, LiteralNode) else False
                self.position = mark
            # Single expression in parentheses
            expr, cacheable = self._parse_expression()
            self._consume(TokenType.PAREN_CLOSE)
            return expr, cacheable
        raise XPathSyntaxError(
            f"Unexpected token: {t}",
            position=t.position,
            expression=self.expression,
        )

    def _parse_function_call(self) -> tuple[ASTNode, bool]:
        name = self._consume().value
        self._consume(TokenType.PAREN_OPEN)
        args: list[ASTNode] = []
        if self._current().type != TokenType.PAREN_CLOSE:
            node, _ = self._parse_expression()
            args.append(node)
            while self._current().type == TokenType.COMMA:
                self._consume(TokenType.COMMA)
                node, _ = self._parse_expression()
                args.append(node)
        self._consume(TokenType.PAREN_CLOSE)
        if name.lower() not in FUNCTIONS:
            raise unknown_function_error(name, self.expression)
        return FunctionCallNode(name, args), False

    def _parse_path(
        self,
        is_absolute: bool,
        first_step: Optional[str] = None,
        allow_predicate: bool = True,
        leading_descendant: bool = False,
    ) -> tuple[PathNode, bool]:
        segments: list[PathSegment] = []
        cacheable = is_absolute
        step_tokens = (TokenType.DOT, TokenType.DOTDOT, TokenType.IDENTIFIER)

        def _add_descendant_marker() -> None:
            token = self._current()
            if token.type not in step_tokens:
                raise XPathSyntaxError("Expected a step after '//'", position=token.position, expression=self.expression)
            # Empty step represents the descendant-or-self part of the abbreviation.
            segments.append(PathSegment(""))

        if leading_descendant:
            _add_descendant_marker()

        def _add_step_and_optional_predicate(step: str) -> bool:
            """
            Append a step (segment) with an optional predicate, and then
            consume a trailing '/' if present.

            Returns True if a '/' was consumed (meaning another step may follow),
            otherwise False.
            """
            nonlocal cacheable
            seg = PathSegment(step, None)
            if step.endswith(":*"):
                # The binding depends on the module that wrote the expression, so a
                # run-wide cache keyed by path text must not share it.
                cacheable = False
            segments.append(seg)
            while self._current().type == TokenType.BRACKET_OPEN:
                if not allow_predicate:
                    raise XPathSyntaxError(
                        "Predicates are not allowed in this path context",
                        position=self._current().position,
                        expression=self.expression,
                    )
                self._consume(TokenType.BRACKET_OPEN)
                pred_node, pred_cacheable = self._parse_expression()
                if seg.predicate is None:
                    seg.predicate = pred_node
                else:
                    seg.predicate = BinaryOpNode(seg.predicate, "and", pred_node)
                cacheable = cacheable and pred_cacheable
                self._consume(TokenType.BRACKET_CLOSE)
            if self._current().type == TokenType.SLASH:
                self._consume()
                return True
            if _is_descendant_separator(self._current()):
                self._consume()
                _add_descendant_marker()
                return True
            return False

        if first_step is not None:
            # Stop when '.' is not followed by '/', so `. div 2` leaves div for
            # the multiplicative operator instead of treating it as a step name.
            if not _add_step_and_optional_predicate(first_step):
                return PathNode(segments, is_absolute, is_cacheable=cacheable), cacheable
        while self._current().type in step_tokens:
            step = self._consume().value
            if not _add_step_and_optional_predicate(step):
                break
        return PathNode(segments, is_absolute, is_cacheable=cacheable), cacheable
