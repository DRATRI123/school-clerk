"""AST node types. Only these node types can ever be evaluated."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True, slots=True)
class Literal:
    value: object
    pos: int = 0


@dataclass(frozen=True, slots=True)
class FieldRef:
    path: str  # e.g. "employee.date_of_birth" or "basic_salary"
    pos: int = 0


@dataclass(frozen=True, slots=True)
class Unary:
    op: str  # "-", "+", "NOT"
    operand: Node
    pos: int = 0


@dataclass(frozen=True, slots=True)
class Binary:
    op: str
    left: Node
    right: Node
    pos: int = 0


@dataclass(frozen=True, slots=True)
class Call:
    name: str  # upper-cased function name
    args: tuple[Node, ...] = field(default_factory=tuple)
    pos: int = 0


Node = Literal | FieldRef | Unary | Binary | Call


def walk(node: Node):
    """Yield every node in the tree (pre-order)."""
    stack = [node]
    while stack:
        cur = stack.pop()
        yield cur
        if isinstance(cur, Unary):
            stack.append(cur.operand)
        elif isinstance(cur, Binary):
            stack.extend((cur.right, cur.left))
        elif isinstance(cur, Call):
            stack.extend(reversed(cur.args))


def depth(node: Node) -> int:
    if isinstance(node, Unary):
        return 1 + depth(node.operand)
    if isinstance(node, Binary):
        return 1 + max(depth(node.left), depth(node.right))
    if isinstance(node, Call):
        return 1 + max((depth(a) for a in node.args), default=0)
    return 1
