"""Formula engine errors.

Every error carries a machine-readable ``code`` (for UI translation into
Gujarati/English) and an optional source ``position`` so the formula editor
can highlight the offending token.
"""

from __future__ import annotations


class FormulaError(Exception):
    code = "formula_error"

    def __init__(self, message: str, position: int | None = None, *, code: str | None = None):
        super().__init__(message)
        self.message = message
        self.position = position
        if code:
            self.code = code

    def to_dict(self) -> dict:
        return {"code": self.code, "message": self.message, "position": self.position}


class FormulaSyntaxError(FormulaError):
    code = "syntax_error"


class FormulaValidationError(FormulaError):
    code = "validation_error"


class FormulaTypeError(FormulaError):
    code = "type_error"


class FormulaEvaluationError(FormulaError):
    code = "evaluation_error"


class FormulaLimitError(FormulaError):
    code = "limit_exceeded"


class CircularReferenceError(FormulaError):
    code = "circular_reference"

    def __init__(self, cycle: list[str]):
        super().__init__("Circular reference: " + " → ".join(cycle))
        self.cycle = cycle

    def to_dict(self) -> dict:
        d = super().to_dict()
        d["cycle"] = self.cycle
        return d
