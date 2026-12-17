"""Helper for tests that read the syntax tree of a module one scope at a time."""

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
