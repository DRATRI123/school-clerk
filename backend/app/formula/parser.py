"""Recursive-descent parser producing a safe AST.

Precedence, lowest to highest::

    OR
    AND
    NOT (prefix)
    = != < <= > >=
    &            (text concatenation)
    + -
    * / %        (% is modulus; use PERCENT(value, rate) for percentages)
    unary + -
    ^            (power, right-associative)
    primary: literal | field | function call | ( expr )
"""

from __future__ import annotations

from .ast import Binary, Call, FieldRef, Literal, Node, Unary
from .errors import FormulaLimitError, FormulaSyntaxError
from .lexer import T, Token, tokenize

MAX_DEPTH = 60
MAX_NODES = 2000


class _Parser:
    def __init__(self, tokens: list[Token]):
        self.tokens = tokens
        self.i = 0
        self.depth = 0
        self.nodes = 0

    # -- helpers -------------------------------------------------------
    @property
    def cur(self) -> Token:
        return self.tokens[self.i]

    def advance(self) -> Token:
        tok = self.tokens[self.i]
        self.i += 1
        return tok

    def expect(self, t: T, what: str) -> Token:
        if self.cur.type != t:
            raise FormulaSyntaxError(f"Expected {what}", self.cur.pos)
        return self.advance()

    def node(self, n: Node) -> Node:
        self.nodes += 1
        if self.nodes > MAX_NODES:
            raise FormulaLimitError(f"Formula is too large (more than {MAX_NODES} elements)")
        return n

    def enter(self) -> None:
        self.depth += 1
        if self.depth > MAX_DEPTH:
            raise FormulaLimitError(f"Formula nesting deeper than {MAX_DEPTH} levels", self.cur.pos)

    def leave(self) -> None:
        self.depth -= 1

    # -- grammar -------------------------------------------------------
    def parse(self) -> Node:
        if self.cur.type == T.EOF:
            raise FormulaSyntaxError("Formula is empty", 0)
        expr = self.or_expr()
        if self.cur.type != T.EOF:
            raise FormulaSyntaxError(f"Unexpected '{self.cur.value}'", self.cur.pos)
        return expr

    def or_expr(self) -> Node:
        left = self.and_expr()
        while self.cur.type == T.OR:
            tok = self.advance()
            left = self.node(Binary("OR", left, self.and_expr(), tok.pos))
        return left

    def and_expr(self) -> Node:
        left = self.not_expr()
        while self.cur.type == T.AND:
            tok = self.advance()
            left = self.node(Binary("AND", left, self.not_expr(), tok.pos))
        return left

    def not_expr(self) -> Node:
        if self.cur.type == T.NOT:
            tok = self.advance()
            self.enter()
            operand = self.not_expr()
            self.leave()
            return self.node(Unary("NOT", operand, tok.pos))
        return self.comparison()

    _CMP = {T.EQ: "=", T.NE: "!=", T.LT: "<", T.LE: "<=", T.GT: ">", T.GE: ">="}

    def comparison(self) -> Node:
        left = self.concat()
        while self.cur.type in self._CMP:
            tok = self.advance()
            left = self.node(Binary(self._CMP[tok.type], left, self.concat(), tok.pos))
        return left

    def concat(self) -> Node:
        left = self.additive()
        while self.cur.type == T.AMP:
            tok = self.advance()
            left = self.node(Binary("&", left, self.additive(), tok.pos))
        return left

    def additive(self) -> Node:
        left = self.multiplicative()
        while self.cur.type in (T.PLUS, T.MINUS):
            tok = self.advance()
            left = self.node(Binary(tok.type.value, left, self.multiplicative(), tok.pos))
        return left

    def multiplicative(self) -> Node:
        left = self.unary()
        while self.cur.type in (T.STAR, T.SLASH, T.PERCENT):
            tok = self.advance()
            left = self.node(Binary(tok.type.value, left, self.unary(), tok.pos))
        return left

    def unary(self) -> Node:
        if self.cur.type in (T.MINUS, T.PLUS):
            tok = self.advance()
            self.enter()
            operand = self.unary()
            self.leave()
            return self.node(Unary(tok.type.value, operand, tok.pos))
        return self.power()

    def power(self) -> Node:
        base = self.primary()
        if self.cur.type == T.CARET:
            tok = self.advance()
            self.enter()
            exponent = self.unary()  # right-assoc, allows 2^-1
            self.leave()
            return self.node(Binary("^", base, exponent, tok.pos))
        return base

    def primary(self) -> Node:
        tok = self.cur
        if tok.type == T.NUMBER or tok.type == T.STRING:
            self.advance()
            return self.node(Literal(tok.value, tok.pos))
        if tok.type == T.TRUE:
            self.advance()
            return self.node(Literal(True, tok.pos))
        if tok.type == T.FALSE:
            self.advance()
            return self.node(Literal(False, tok.pos))
        if tok.type == T.NULL:
            self.advance()
            return self.node(Literal(None, tok.pos))
        if tok.type == T.LPAREN:
            self.advance()
            self.enter()
            expr = self.or_expr()
            self.leave()
            self.expect(T.RPAREN, "')'")
            return expr
        if tok.type == T.IDENT:
            self.advance()
            if self.cur.type == T.LPAREN:
                return self.call(tok)
            return self.node(FieldRef(str(tok.value), tok.pos))
        if tok.type in (T.AND, T.OR) and self.tokens[self.i + 1].type == T.LPAREN:
            self.advance()  # AND(...) / OR(...) function-call form
            return self.call(tok)
        if tok.type == T.EOF:
            raise FormulaSyntaxError("Formula ends unexpectedly", tok.pos)
        raise FormulaSyntaxError(f"Unexpected '{tok.value}'", tok.pos)

    def call(self, name_tok: Token) -> Node:
        name = str(name_tok.value)
        if "." in name:
            raise FormulaSyntaxError(f"Invalid function name '{name}'", name_tok.pos)
        self.expect(T.LPAREN, "'('")
        self.enter()
        args: list[Node] = []
        if self.cur.type != T.RPAREN:
            args.append(self.or_expr())
            while self.cur.type == T.COMMA:
                self.advance()
                args.append(self.or_expr())
        self.leave()
        self.expect(T.RPAREN, "')' to close function call")
        return self.node(Call(name.upper(), tuple(args), name_tok.pos))


def parse(source: str) -> Node:
    return _Parser(tokenize(source)).parse()
