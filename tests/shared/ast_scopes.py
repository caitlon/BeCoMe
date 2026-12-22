"""Helpers for tests that read the syntax tree of a module one scope at a time."""

import ast
from collections.abc import Iterable, Iterator

# Nodes that open a scope of their own. A name bound inside one is not bound in the block around it.
NEW_SCOPES = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)


def scope_nodes(statements: Iterable[ast.AST]) -> Iterator[ast.AST]:
    """Yield every node of a block without entering a nested function, lambda or class.

    :param statements: The statements of one block, such as a function body or the body of an
        ``except`` handler.
    :return: The nodes of the block and of every statement nested in it (``if``, ``try``,
        ``with`` and loops included), without the scopes that open inside it and without
        anything in them.
    """
    stack = [node for node in statements if not isinstance(node, NEW_SCOPES)]
    while stack:
        node = stack.pop()
        yield node
        stack.extend(
            child for child in ast.iter_child_nodes(node) if not isinstance(child, NEW_SCOPES)
        )


def bindings(statements: Iterable[ast.AST], name: str) -> Iterator[ast.AST]:
    """Yield every node of a block that binds a name there, whatever the form.

    Read are assignments, ``for`` and ``with`` targets, ``:=``, ``except ... as``, imports, the
    captures of a ``match`` and nested functions and classes. A star import can bind any name, so
    it counts for each.

    :param statements: The statements of one block, as for :func:`scope_nodes`.
    :param name: The name to look for.
    :return: The binding nodes. What a nested scope binds inside itself does not count.
    """
    stack = list(statements)
    while stack:
        node = stack.pop()
        if binds_name(node, name):
            yield node
        if not isinstance(node, NEW_SCOPES):
            stack.extend(ast.iter_child_nodes(node))


def binds_name(node: ast.AST, name: str) -> bool:
    """Tell whether a single node binds a name in the block it sits in."""
    match node:
        case ast.Name(id=bound, ctx=ast.Store()):
            return bound == name
        case ast.alias():
            return node.name == "*" or (node.asname or node.name.partition(".")[0]) == name
        case ast.MatchMapping(rest=bound):
            return bound == name
        case (
            ast.ExceptHandler(name=bound)
            | ast.MatchAs(name=bound)
            | ast.MatchStar(name=bound)
            | ast.FunctionDef(name=bound)
            | ast.AsyncFunctionDef(name=bound)
            | ast.ClassDef(name=bound)
        ):
            return bound == name
    return False
