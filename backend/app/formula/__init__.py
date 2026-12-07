"""Safe formula engine (no eval). Public API."""

from __future__ import annotations

import datetime as dt
from collections.abc import Mapping

from .analysis import dependents, references, topological_order, validate
from .errors import (
    CircularReferenceError,
    FormulaError,
    FormulaEvaluationError,
    FormulaLimitError,
    FormulaSyntaxError,
    FormulaTypeError,
    FormulaValidationError,
)
from .evaluator import Evaluator, ReferenceResolver
from .functions import REGISTRY, describe_functions
from .parser import parse


def evaluate(
    source: str,
    context: Mapping[str, object] | None = None,
    *,
    today: dt.date | None = None,
    resolver: ReferenceResolver | None = None,
    blank_as_zero: bool = False,
    aliases: Mapping[str, str] | None = None,
) -> object:
    """Parse and evaluate a formula in one call."""
    return Evaluator(context, today=today, resolver=resolver, blank_as_zero=blank_as_zero, aliases=aliases).evaluate(
        parse(source)
    )


__all__ = [
    "CircularReferenceError",
    "Evaluator",
    "FormulaError",
    "FormulaEvaluationError",
    "FormulaLimitError",
    "FormulaSyntaxError",
    "FormulaTypeError",
    "FormulaValidationError",
    "REGISTRY",
    "ReferenceResolver",
    "dependents",
    "describe_functions",
    "evaluate",
    "parse",
    "references",
    "topological_order",
    "validate",
]
