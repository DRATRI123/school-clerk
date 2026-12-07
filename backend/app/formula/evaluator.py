"""Safe AST evaluator.

No ``eval``/``exec``. Only the node types in :mod:`ast` are interpreted, only
functions in the whitelist registry can be called, numbers are ``Decimal``,
and every evaluation is bounded by a step budget.
"""

from __future__ import annotations

import datetime as dt
import decimal
from collections.abc import Callable, Mapping
from decimal import Decimal

from .ast import Binary, Call, FieldRef, Literal, Node, Unary
from .errors import FormulaEvaluationError, FormulaLimitError, FormulaTypeError
from .functions import REGISTRY
from .values import as_bool, as_number, normalize, to_text, type_name

MAX_STEPS = 20_000
MAX_TEXT = 10_000
MAX_LIST = 10_000
MAX_EXPONENT = 1000

# Resolver signature: (entity, record_id or None for "linked record", field) -> value
ReferenceResolver = Callable[[str, str | None, str], object]

_DECIMAL_CTX = decimal.Context(
    prec=34,
    rounding=decimal.ROUND_HALF_EVEN,
    Emax=999_999,
    Emin=-999_999,
    traps=[decimal.InvalidOperation, decimal.DivisionByZero, decimal.Overflow],
)

_MISSING = object()


class Evaluator:
    def __init__(
        self,
        context: Mapping[str, object] | None = None,
        *,
        today: dt.date | None = None,
        resolver: ReferenceResolver | None = None,
        aliases: Mapping[str, str] | None = None,
        blank_as_zero: bool = False,
        max_steps: int = MAX_STEPS,
    ):
        self.context = context or {}
        self.today = today or dt.date.today()
        self.resolver = resolver
        self.aliases = {k.casefold(): v for k, v in (aliases or {}).items()}
        self.blank_as_zero = blank_as_zero
        self.max_steps = max_steps
        self.steps = 0

    # ------------------------------------------------------------------
    def evaluate(self, node: Node) -> object:
        with decimal.localcontext(_DECIMAL_CTX):
            try:
                return self.eval(node)
            except decimal.Overflow as exc:
                raise FormulaLimitError("Number too large") from exc
            except decimal.DivisionByZero as exc:
                raise FormulaEvaluationError("Division by zero", code="division_by_zero") from exc
            except decimal.InvalidOperation as exc:
                raise FormulaEvaluationError("Invalid arithmetic operation") from exc
            except RecursionError as exc:  # pragma: no cover - parser limits depth first
                raise FormulaLimitError("Formula too deeply nested") from exc

    def eval(self, node: Node) -> object:
        self.steps += 1
        if self.steps > self.max_steps:
            raise FormulaLimitError("Calculation exceeded the allowed number of steps")

        if isinstance(node, Literal):
            return node.value
        if isinstance(node, FieldRef):
            return self.lookup_field(node)
        if isinstance(node, Unary):
            v = self.eval(node.operand)
            if node.op == "NOT":
                return not as_bool(v, "NOT operand", node.pos)
            n = self._num(v, "operand", node.pos)
            return -n if node.op == "-" else n
        if isinstance(node, Binary):
            if node.op == "AND":
                return as_bool(self.eval(node.left), "AND operand", node.left.pos) and as_bool(
                    self.eval(node.right), "AND operand", node.right.pos
                )
            if node.op == "OR":
                return as_bool(self.eval(node.left), "OR operand", node.left.pos) or as_bool(
                    self.eval(node.right), "OR operand", node.right.pos
                )
            return self.binary_op(node.op, self.eval(node.left), self.eval(node.right), node.pos)
        if isinstance(node, Call):
            return self.call(node)
        raise FormulaEvaluationError(f"Unsupported expression {type(node).__name__}")  # pragma: no cover

    # ------------------------------------------------------------------
    def _num(self, v, what, pos) -> Decimal:
        if v is None and self.blank_as_zero:
            return Decimal(0)
        return as_number(v, what, pos)

    def check_text(self, s: str) -> str:
        if len(s) > MAX_TEXT:
            raise FormulaLimitError("Text result too long")
        return s

    def binary_op(self, op: str, a, b, pos):
        if op == "&":
            return self.check_text(to_text(a) + to_text(b))
        if op in ("=", "!="):
            eq = self._equal(a, b, pos)
            return eq if op == "=" else not eq
        if op in ("<", "<=", ">", ">="):
            a, b = self._comparable(a, b, pos)
            return {"<": a < b, "<=": a <= b, ">": a > b, ">=": a >= b}[op]

        # date arithmetic: date ± days, date − date
        if isinstance(a, dt.date) and op in ("+", "-"):
            if isinstance(b, dt.date) and op == "-":
                return Decimal((a - b).days)
            days = self._num(b, "days", pos)
            if days != days.to_integral_value():
                raise FormulaTypeError("Days added to a date must be whole", pos)
            try:
                delta = dt.timedelta(days=int(days))
                return a + delta if op == "+" else a - delta
            except OverflowError as exc:
                raise FormulaEvaluationError("Date out of range", pos) from exc

        x = self._num(a, "left side", pos)
        y = self._num(b, "right side", pos)
        if op == "+":
            return x + y
        if op == "-":
            return x - y
        if op == "*":
            return x * y
        if op in ("/", "%"):
            if y == 0:
                raise FormulaEvaluationError("Division by zero", pos, code="division_by_zero")
            return x / y if op == "/" else x % y
        if op == "^":
            if abs(y) > MAX_EXPONENT:
                raise FormulaLimitError("Exponent too large", pos)
            if x == 0 and y < 0:
                raise FormulaEvaluationError("Division by zero", pos, code="division_by_zero")
            if x < 0 and y != y.to_integral_value():
                raise FormulaEvaluationError("Fractional power of a negative number", pos)
            return x**y
        raise FormulaEvaluationError(f"Unknown operator {op}", pos)  # pragma: no cover

    def _equal(self, a, b, pos) -> bool:
        if a is None or b is None:
            return (a is None or a == "") and (b is None or b == "")
        if type_name(a) != type_name(b):
            raise FormulaTypeError(f"Cannot compare {type_name(a)} with {type_name(b)}", pos)
        return a == b

    def _comparable(self, a, b, pos):
        if a is None and self.blank_as_zero:
            a = Decimal(0)
        if b is None and self.blank_as_zero:
            b = Decimal(0)
        ta, tb = type_name(a), type_name(b)
        if ta != tb or ta not in ("number", "text", "date"):
            raise FormulaTypeError(f"Cannot compare {ta} with {tb}", pos)
        return a, b

    # ------------------------------------------------------------------
    def call(self, node: Call):
        spec = REGISTRY.get(node.name)
        if spec is None:
            raise FormulaEvaluationError(f"Unknown function {node.name}", node.pos, code="unknown_function")
        n = len(node.args)
        if n < spec.min_args or (spec.max_args is not None and n > spec.max_args):
            raise FormulaEvaluationError(f"{node.name}: wrong number of arguments", node.pos, code="arity")
        try:
            if spec.lazy:
                return spec.impl(self, node.args)
            return spec.impl(self, [self.eval(a) for a in node.args])
        except (FormulaEvaluationError, FormulaTypeError) as exc:
            if exc.position is None:
                exc.position = node.pos
            raise

    def lookup_field(self, node: FieldRef):
        path = self.aliases.get(node.path.casefold(), node.path)
        value = self._resolve_path(path)
        if value is _MISSING:
            raise FormulaEvaluationError(f"Unknown field '{node.path}'", node.pos, code="unknown_field")
        value = normalize(value)
        if isinstance(value, list) and len(value) > MAX_LIST:
            raise FormulaLimitError("Table has too many rows", node.pos)
        return value

    def _resolve_path(self, path: str):
        ctx = self.context
        if path in ctx:
            return ctx[path]
        parts = path.split(".")
        cur: object = ctx
        for i, part in enumerate(parts):
            if isinstance(cur, Mapping):
                if part not in cur:
                    return _MISSING
                cur = cur[part]
            elif isinstance(cur, (list, tuple)):
                # project a column out of a repeating table: items.amount
                col = []
                rest = ".".join(parts[i:])
                for row in cur:
                    if not isinstance(row, Mapping):
                        return _MISSING
                    sub = Evaluator(row)._resolve_path(rest)
                    if sub is _MISSING:
                        return _MISSING
                    col.append(sub)
                return col
            else:
                return _MISSING
        return cur

    def resolve_reference(self, entity: str, record_id: str | None, field: str):
        if self.resolver is None:
            raise FormulaEvaluationError("Record lookups are not available in this calculation", code="no_resolver")
        try:
            return normalize(self.resolver(entity, record_id, field))
        except PermissionError as exc:
            raise FormulaEvaluationError(f"Not permitted to read {entity}.{field}", code="forbidden") from exc
        except KeyError as exc:
            raise FormulaEvaluationError(f"{entity}.{field} not found", code="unknown_field") from exc
