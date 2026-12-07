"""Tokenizer for the SCHOOL CLERK PRO formula language.

The language is intentionally small and spreadsheet-like::

    IF(YEARS_BETWEEN(employee.appointment_date, TODAY()) >= 10, "Eligible", "Not yet")
    basic_salary * da_rate / 100
    SUM(deductions.amount)

No identifier is ever looked up in Python's namespace; the lexer only produces
tokens which the parser turns into an AST of explicitly allowed node types.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from enum import Enum

from .errors import FormulaLimitError, FormulaSyntaxError

MAX_FORMULA_LENGTH = 5000


class T(str, Enum):
    NUMBER = "NUMBER"
    STRING = "STRING"
    IDENT = "IDENT"  # possibly dotted: employee.date_of_birth
    TRUE = "TRUE"
    FALSE = "FALSE"
    NULL = "NULL"
    AND = "AND"
    OR = "OR"
    NOT = "NOT"
    LPAREN = "("
    RPAREN = ")"
    COMMA = ","
    PLUS = "+"
    MINUS = "-"
    STAR = "*"
    SLASH = "/"
    PERCENT = "%"
    CARET = "^"
    AMP = "&"
    EQ = "="
    NE = "!="
    LT = "<"
    LE = "<="
    GT = ">"
    GE = ">="
    EOF = "EOF"


@dataclass(frozen=True, slots=True)
class Token:
    type: T
    value: object
    pos: int


KEYWORDS = {
    "TRUE": T.TRUE,
    "FALSE": T.FALSE,
    "NULL": T.NULL,
    "AND": T.AND,
    "OR": T.OR,
    "NOT": T.NOT,
}

_TWO_CHAR = {
    "<=": T.LE,
    ">=": T.GE,
    "!=": T.NE,
    "<>": T.NE,
    "==": T.EQ,
    "&&": T.AND,
    "||": T.OR,
}

_ONE_CHAR = {
    "(": T.LPAREN,
    ")": T.RPAREN,
    ",": T.COMMA,
    "+": T.PLUS,
    "-": T.MINUS,
    "*": T.STAR,
    "×": T.STAR,  # users paste × and ÷ from documents
    "/": T.SLASH,
    "÷": T.SLASH,
    "%": T.PERCENT,
    "^": T.CARET,
    "&": T.AMP,
    "=": T.EQ,
    "<": T.LT,
    ">": T.GT,
    "!": T.NOT,
}


def _is_ident_start(ch: str) -> bool:
    return ch.isalpha() or ch == "_"


def _is_ident_part(ch: str) -> bool:
    # isalnum() accepts Gujarati letters too, but Gujarati vowel signs
    # (matras) are combining marks, so allow those explicitly.
    return ch.isalnum() or ch == "_" or "ઁ" <= ch <= "૿"


def tokenize(source: str) -> list[Token]:
    if len(source) > MAX_FORMULA_LENGTH:
        raise FormulaLimitError(f"Formula longer than {MAX_FORMULA_LENGTH} characters")

    tokens: list[Token] = []
    i, n = 0, len(source)
    while i < n:
        ch = source[i]
        if ch.isspace():
            i += 1
            continue

        # Numbers: 123, 12.5, .5 ; Gujarati digits ૦-૯ are normalised.
        if ch.isdigit() or (ch == "." and i + 1 < n and source[i + 1].isdigit()):
            start = i
            while i < n and (source[i].isdigit() or source[i] == "."):
                i += 1
            raw = source[start:i]
            digits = "".join(str(int(c)) if c.isdigit() else c for c in raw)
            if digits.count(".") > 1:
                raise FormulaSyntaxError(f"Invalid number '{raw}'", start)
            try:
                tokens.append(Token(T.NUMBER, Decimal(digits), start))
            except InvalidOperation as exc:  # pragma: no cover - defensive
                raise FormulaSyntaxError(f"Invalid number '{raw}'", start) from exc
            continue

        if ch in ('"', "'"):
            quote, start = ch, i
            i += 1
            buf: list[str] = []
            while i < n and source[i] != quote:
                if source[i] == "\\" and i + 1 < n:
                    i += 1
                buf.append(source[i])
                i += 1
            if i >= n:
                raise FormulaSyntaxError("Unterminated string", start)
            i += 1
            tokens.append(Token(T.STRING, "".join(buf), start))
            continue

        # {Field Label With Spaces} → identifier, convenient for non-programmers
        if ch == "{":
            start = i
            end = source.find("}", i)
            if end == -1:
                raise FormulaSyntaxError("Unterminated {field} reference", start)
            name = source[i + 1 : end].strip()
            if not name:
                raise FormulaSyntaxError("Empty {field} reference", start)
            tokens.append(Token(T.IDENT, name, start))
            i = end + 1
            continue

        if _is_ident_start(ch):
            start = i
            while i < n and (
                _is_ident_part(source[i]) or (source[i] == "." and i + 1 < n and _is_ident_start(source[i + 1]))
            ):
                i += 1
            word = source[start:i]
            kw = KEYWORDS.get(word.upper())
            if kw is not None:
                tokens.append(Token(kw, word.upper(), start))
            else:
                tokens.append(Token(T.IDENT, word, start))
            continue

        two = source[i : i + 2]
        if two in _TWO_CHAR:
            tokens.append(Token(_TWO_CHAR[two], two, i))
            i += 2
            continue
        if ch in _ONE_CHAR:
            tokens.append(Token(_ONE_CHAR[ch], ch, i))
            i += 1
            continue

        raise FormulaSyntaxError(f"Unexpected character '{ch}'", i)

    tokens.append(Token(T.EOF, None, n))
    return tokens
