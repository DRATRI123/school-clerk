"""Static analysis: validation, reference extraction, dependency graphs."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Mapping

from .ast import Call, FieldRef, Node, walk
from .errors import CircularReferenceError, FormulaError, FormulaValidationError
from .functions import REGISTRY
from .parser import parse


def references(node: Node) -> set[str]:
    """Field paths referenced by a formula (function names excluded)."""
    return {n.path for n in walk(node) if isinstance(n, FieldRef)}


def _known(path: str, known: set[str]) -> bool:
    if path in known:
        return True
    parts = path.split(".")
    for i in range(1, len(parts)):
        prefix = ".".join(parts[:i])
        if prefix + ".*" in known:
            return True
    return False


def validate(
    source: str, known_fields: Iterable[str] | None = None, aliases: Mapping[str, str] | None = None
) -> tuple[Node | None, list[dict]]:
    """Parse and statically check a formula.

    Returns ``(ast, errors)``; ``errors`` is a list of ``FormulaError.to_dict()``.
    ``known_fields`` may contain wildcards like ``employee.*``.
    """
    try:
        tree = parse(source)
    except FormulaError as exc:
        return None, [exc.to_dict()]

    errors: list[dict] = []
    known = set(known_fields) if known_fields is not None else None
    alias_map = {k.casefold(): v for k, v in (aliases or {}).items()}
    for n in walk(tree):
        if isinstance(n, Call):
            spec = REGISTRY.get(n.name)
            if spec is None:
                errors.append(
                    FormulaValidationError(f"Unknown function {n.name}", n.pos, code="unknown_function").to_dict()
                )
                continue
            count = len(n.args)
            if count < spec.min_args or (spec.max_args is not None and count > spec.max_args):
                expect = (
                    f"{spec.min_args}"
                    if spec.max_args == spec.min_args
                    else f"{spec.min_args}+"
                    if spec.max_args is None
                    else f"{spec.min_args}-{spec.max_args}"
                )
                errors.append(
                    FormulaValidationError(
                        f"{n.name} expects {expect} arguments, got {count}. Usage: {spec.signature}",
                        n.pos,
                        code="arity",
                    ).to_dict()
                )
        elif isinstance(n, FieldRef) and known is not None:
            path = alias_map.get(n.path.casefold(), n.path)
            if not _known(path, known):
                errors.append(
                    FormulaValidationError(f"Unknown field '{n.path}'", n.pos, code="unknown_field").to_dict()
                )
    return tree, errors


def topological_order(deps: Mapping[str, set[str]]) -> list[str]:
    """Order computed fields so each comes after the fields it depends on.

    ``deps`` maps a computed field key to the keys it references. References to
    keys not in ``deps`` are inputs and impose no ordering. Raises
    :class:`CircularReferenceError` with the cycle path.
    """
    nodes = set(deps)
    graph = {k: {d for d in v if d in nodes} for k, v in deps.items()}

    WHITE, GREY, BLACK = 0, 1, 2
    color = defaultdict(int)
    order: list[str] = []

    for root in sorted(nodes):
        if color[root] != WHITE:
            continue
        # iterative DFS to avoid recursion limits on large forms
        stack: list[tuple[str, list[str]]] = [(root, sorted(graph[root]))]
        path = [root]
        color[root] = GREY
        while stack:
            node, children = stack[-1]
            if children:
                child = children.pop(0)
                if color[child] == GREY:
                    cycle = path[path.index(child) :] + [child]
                    raise CircularReferenceError(cycle)
                if color[child] == WHITE:
                    color[child] = GREY
                    path.append(child)
                    stack.append((child, sorted(graph[child])))
            else:
                color[node] = BLACK
                order.append(node)
                stack.pop()
                path.pop()
    return order


def dependents(deps: Mapping[str, set[str]], changed: set[str]) -> set[str]:
    """All computed fields that must be recalculated when ``changed`` change."""
    reverse: dict[str, set[str]] = defaultdict(set)
    for k, refs in deps.items():
        for r in refs:
            reverse[r].add(k)
    out: set[str] = set()
    frontier = list(changed)
    while frontier:
        cur = frontier.pop()
        for d in reverse.get(cur, ()):
            if d not in out:
                out.add(d)
                frontier.append(d)
    return out
