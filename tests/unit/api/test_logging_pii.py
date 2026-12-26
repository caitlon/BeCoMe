"""Static guard against personal data reaching the logs.

Every log record in ``api/`` carries its structured context through ``extra={...}``,
so the keys of those dict literals are the complete list of field names the drain can
ever receive. This walks the package's syntax tree and fails on a key that names a
credential or a raw identifier, which keeps the rule from depending on a reviewer
noticing it. ``docs/security.md`` states the rule; this enforces it with the names in
``tests/guards/log_field_guard.py``, which also checks every record the tests emit.

The keys come from more than the literal ``extra={...}``. The resolver follows

* ``extra=<name>`` and ``{**name}``: every binding of the name and every constant-key store
  ``name["key"] = ...`` in the scope that owns the name (the nearest enclosing function that
  binds it, or the module), wherever they sit in it, nested functions included;
* ``{**helper(...)}`` and ``extra=helper(...)``: the keys of the dicts the function returns,
  where ``helper`` is a function of the same module or a method reached as ``self.helper``;
* ``{**fields}`` where ``fields`` is the ``**fields`` parameter of a private function: the
  keyword names its callers in the same module pass, and the spreads they pass in turn.

Values are read too: a dict written inside one, at any depth, in a list, a tuple, a
comprehension or a ``dict(...)`` call, and behind a name or a helper as above. A value that cannot
be followed to a dict (``"context": payload``, a helper of another module, a name that a tuple
unpacks) is not reported; ``tests/guards/log_field_guard.py`` reads it on the emitted record.

What it cannot follow it reports as unresolved: a parameter other than the ``**kwargs`` of a
private function, an attribute, a call into another module, a comprehension, a computed key at any
depth, a name bound by anything but a plain assignment of a dict (a loop, a tuple, ``with``,
``except``, ``match``, an import, a lambda parameter), a dict that is bound to another name, passed
to a call or used through any attribute but ``get``, ``items``, ``keys``, ``values`` and ``copy``, a
helper whose name is bound more than once (as the ``extra`` or a spread), a private function that nothing calls, that is used as a
value or that is reached through an attribute it cannot match, and a ``**`` spread into a log call.
An unresolved expression fails ``test_every_extra_field_name_can_be_read`` unless it is in
``ALLOWED_UNRESOLVED`` with the number of places it stands in and the reason it is safe.
"""

import ast
from collections import Counter
from pathlib import Path
from typing import NamedTuple

import pytest

from tests.guards.log_field_guard import ALLOWED_KEYS, is_forbidden
from tests.shared.ast_scopes import bindings, binds_name, scope_nodes

API_ROOT = Path(__file__).resolve().parents[3] / "api"

_Function = ast.FunctionDef | ast.AsyncFunctionDef
_Scope = _Function | ast.Lambda | ast.Module
_FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)
_SCOPES = (*_FUNCTIONS, ast.Lambda, ast.Module)

# What reads a dict without changing it. Any other attribute of a dict name is unresolved.
_READ_METHODS = frozenset({"copy", "get", "items", "keys", "values"})
# Builtins that return the items of their argument.
_COPIES = frozenset({"dict", "list", "reversed", "sorted", "tuple"})

# Methods of a logger. A ``**`` spread into one of these calls can carry ``extra``.
LOG_METHODS = frozenset(
    {"debug", "info", "warning", "warn", "error", "exception", "critical", "fatal", "log"}
)


# Statements and expressions that read a dict without changing it or keeping a reference to it.
_HARMLESS = (
    ast.Return,
    ast.Compare,
    ast.UnaryOp,
    ast.If,
    ast.While,
    ast.Assert,
    ast.For,
    ast.comprehension,
    ast.Starred,
    ast.Expr,
)


class _Unresolved(NamedTuple):
    """An ``extra`` expression the resolver could not read.

    :param function: The function the expression sits in, ``Class.method`` for a method and
        ``<module>`` outside any function.
    :param expression: The source text of the expression.
    :param line: Its line.
    :param column: Its column, which tells two equal expressions of one line apart.
    """

    function: str
    expression: str
    line: int
    column: int


class _Allowance(NamedTuple):
    """Why an expression the resolver cannot read is safe.

    :param places: How many places of the function hold the expression. One more fails, so an
        entry never covers a place written after it.
    :param reason: Why the fields are safe in each of them.
    """

    places: int
    reason: str


# Expressions the resolver cannot read and that are safe. The key is ``(module under api/,
# enclosing function, expression)``: no line number, so an edit above it does not break the
# entry. An entry that covers more or fewer places than there are fails a test, so the list can
# neither grow stale nor cover a new log call.
ALLOWED_UNRESOLVED: dict[tuple[str, str, str], _Allowance] = {}


def _called_name(func: ast.expr) -> str:
    """Return the name a call goes to: a bare name, or the attribute of ``self.x``."""
    return func.id if isinstance(func, ast.Name) else getattr(func, "attr", "")


def _parameters(function: _Function | ast.Lambda) -> list[ast.arg]:
    """Return every parameter of a function, ``*args`` and ``**kwargs`` included."""
    arguments = function.args
    extra = (arguments.vararg, arguments.kwarg)
    return [
        *arguments.posonlyargs,
        *arguments.args,
        *arguments.kwonlyargs,
        *(arg for arg in extra if arg is not None),
    ]


def _body(scope: _Scope | ast.ClassDef) -> list[ast.AST]:
    """Return what runs inside a scope, as opposed to its decorators, defaults and bases."""
    return [scope.body] if isinstance(scope, ast.Lambda) else list(scope.body)


def _binds(scope: _Scope, name: str) -> bool:
    """Tell whether a name is local to a scope: a parameter, or bound in the scope's own block.

    A ``global`` or ``nonlocal`` statement hands the name to an outer scope.
    """
    if any(
        isinstance(n, (ast.Global, ast.Nonlocal)) and name in n.names
        for n in scope_nodes(_body(scope))
    ):
        return False
    if not isinstance(scope, ast.Module) and any(p.arg == name for p in _parameters(scope)):
        return True
    return any(True for _ in bindings(_body(scope), name))


def _bound_value(use: ast.Name, parent: ast.AST) -> ast.expr | None:
    """Return the value a plain assignment binds a name to, None for any other binding."""
    if isinstance(parent, ast.Assign) and use in parent.targets:
        return parent.value
    if isinstance(parent, (ast.AnnAssign, ast.NamedExpr)) and parent.target is use:
        return parent.value
    return None


def _is_dict(value: ast.expr | None) -> bool:
    """Tell whether an expression writes a dict out: ``{...}``, or ``dict(...)`` of keywords."""
    return isinstance(value, ast.Dict) or (
        isinstance(value, ast.Call)
        and isinstance(value.func, ast.Name)
        and value.func.id == "dict"
        and not value.args
    )


def _leaves_dict_alone(use: ast.expr, parent: ast.AST) -> bool:
    """Tell whether a use of a dict name, or of an item of the dict, leaves the dict as it is.

    A spread, an ``extra=`` value, a test, a comparison, a loop, ``len``, a list of its keys or a
    return does. Anything else could hand it to code that changes it: a call argument, another
    name, a container, or ``dict(...)``, whose copy shares the nested values.
    """
    if isinstance(parent, ast.Call) and isinstance(parent.func, ast.Name):
        return parent.func.id in {*_COPIES, "len"} - {"dict"}
    if isinstance(parent, ast.keyword):
        return parent.arg in {None, "extra"}
    if isinstance(parent, ast.Dict):
        pairs = zip(parent.keys, parent.values, strict=True)
        return any(key is None and value is use for key, value in pairs)
    return isinstance(parent, _HARMLESS)


class _ExtraResolver:
    """Read the field names of every ``extra=`` argument in one module.

    ``keys`` holds the names it found and ``unresolved`` what it could not read. The module
    docstring says what it follows.
    """

    def __init__(self, path: Path) -> None:
        self.tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        self.parents: dict[ast.AST, ast.AST] = {
            child: parent
            for parent in ast.walk(self.tree)
            for child in ast.iter_child_nodes(parent)
        }
        self.keys: list[tuple[str, int]] = []
        self.unresolved: list[_Unresolved] = []
        self._active: set[str] = set()
        for call in ast.walk(self.tree):
            if isinstance(call, ast.Call):
                self._call(call)

    def _call(self, call: ast.Call) -> None:
        """Resolve the ``extra=`` argument of a call, and any ``**`` spread into a log call."""
        is_log = isinstance(call.func, ast.Attribute) and call.func.attr in LOG_METHODS
        for keyword in call.keywords:
            # ``extra="forbid"`` of a pydantic config is a constant, not log fields.
            if keyword.arg == "extra" and not isinstance(keyword.value, ast.Constant):
                self._fields(keyword.value, call)
            elif keyword.arg is None and is_log:
                # ``**{"extra": ...}`` and ``**kw`` can carry the fields out of sight.
                self._unread(keyword.value, call)

    def _around(self, node: ast.AST, kinds: tuple[type[ast.AST], ...] = _SCOPES) -> ast.AST:
        """Return the nearest scope of the given kinds that a node runs in, never the node itself.

        A decorator, a default and a base class run outside the scope they belong to.
        """
        inner, node = node, self.parents[node]
        while not (isinstance(node, kinds) and inner in _body(node)):
            inner, node = node, self.parents[node]
        return node

    def _scope(self, node: ast.AST) -> _Scope:
        """Return the function, lambda or module a node runs in, the node itself if it is one."""
        return node if isinstance(node, _SCOPES) else self._around(node)

    def _chain(self, node: ast.AST) -> list[_Scope]:
        """Return the scopes a name at a node is looked up in, innermost first, class bodies out."""
        scopes = [self._scope(node)]
        while not isinstance(scopes[-1], ast.Module):
            scopes.append(self._around(scopes[-1]))
        return scopes

    def _qualified_name(self, scope: ast.AST) -> str:
        """Return ``Class.method`` for a scope, ``<module>`` outside any function."""
        parts: list[str] = []
        node: ast.AST | None = scope
        while node is not None:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                parts.append(node.name)
            node = self.parents.get(node)
        return ".".join(reversed(parts)) or "<module>"

    def _unread(self, expression: ast.expr, anchor: ast.expr | ast.stmt) -> None:
        """Record an expression the resolver cannot read, once."""
        found = _Unresolved(
            self._qualified_name(self._scope(anchor)),
            ast.unparse(expression),
            expression.lineno,
            expression.col_offset,
        )
        if found not in self.unresolved:
            self.unresolved.append(found)

    def _function(self, name: str, anchor: ast.AST) -> _Function | None:
        """Find the function a bare name calls: a def in the functions around it, or the module.

        The nearest scope that binds the name decides, so a parameter or an import of the same
        name hides the function. A name bound more than once names none.
        """
        for scope in self._chain(anchor):
            if _binds(scope, name):
                found = list(bindings(_body(scope), name))
                only = found[0] if len(found) == 1 else None
                return only if isinstance(only, _FUNCTIONS) else None
        return None

    def _method(self, name: str, anchor: ast.AST) -> _Function | None:
        """Find a method of the class a node sits in."""
        node = self.parents.get(anchor)
        while node is not None and not isinstance(node, ast.ClassDef):
            node = self.parents.get(node)
        if node is None:
            return None
        return next((s for s in node.body if isinstance(s, _FUNCTIONS) and s.name == name), None)

    def _target(self, func: ast.expr) -> _Function | None:
        """Find the function of this module a callee expression names, if it names one.

        A bare name is a module function (or one nested around the call); ``self.name`` and
        ``cls.name`` are methods of the enclosing class. Nothing else is followed.
        """
        if isinstance(func, ast.Name):
            return self._function(func.id, func)
        if (
            isinstance(func, ast.Attribute)
            and isinstance(func.value, ast.Name)
            and func.value.id in {"self", "cls"}
        ):
            return self._method(func.attr, func)
        return None

    def _fields(self, expression: ast.expr, anchor: ast.expr | ast.stmt) -> None:
        """Collect the field names an expression stands for.

        :param expression: The value of ``extra=``, a ``**`` spread or the dict of a name.
        :param anchor: The node the expression is evaluated at. Its scopes decide which name
            a bare name is and which function a call goes to.
        """
        if isinstance(expression, ast.Dict):
            for key, value in zip(expression.keys, expression.values, strict=True):
                if key is None:
                    self._fields(value, anchor)
                    continue
                self._key(key, key, anchor)
                self._nested(value, anchor)
        elif _is_dict(expression):
            self._keywords(expression, anchor)
        elif isinstance(expression, ast.Name):
            self._name(expression, anchor)
        elif (
            isinstance(expression, ast.Call)
            and (function := self._target(expression.func)) is not None
        ):
            self._returned(function)
        else:
            self._unread(expression, anchor)

    def _key(self, key: ast.expr, expression: ast.expr, anchor: ast.expr | ast.stmt) -> None:
        """Collect a key written as a string; report the expression it sits in for any other."""
        if not self._named(key):
            self._unread(expression, anchor)

    def _named(self, key: ast.expr) -> bool:
        """Collect a key written as a string, and tell whether it is one."""
        if isinstance(key, ast.Constant) and isinstance(key.value, str):
            self.keys.append((key.value, key.lineno))
            return True
        return False

    def _keywords(self, call: ast.Call, anchor: ast.expr | ast.stmt) -> None:
        """Collect the keyword names of a call as field names, its ``**`` spreads included."""
        for keyword in call.keywords:
            if keyword.arg is None:
                self._fields(keyword.value, anchor)
            else:
                self.keys.append((keyword.arg, keyword.value.lineno))
                self._nested(keyword.value, anchor)

    def _nested(self, value: ast.AST, anchor: ast.expr | ast.stmt) -> None:
        """Collect the field names of the dicts written inside a value, at every depth.

        A dict found here is read as strictly as ``extra`` itself. A value it cannot follow to one
        (``payload``, ``build()``, ``item.data``) is not reported, because most hold a number or a
        string: ``tests/guards/log_field_guard.py`` checks those on the emitted records.
        """
        match value:
            case ast.Dict():
                self._fields(value, anchor)
            case ast.DictComp():
                self._key(value.key, value.key, anchor)
                self._nested(value.value, anchor)
            case ast.ListComp() | ast.GeneratorExp():
                self._nested(value.elt, anchor)
            case ast.List() | ast.Tuple() | ast.BoolOp() | ast.BinOp():
                for child in ast.iter_child_nodes(value):
                    self._nested(child, anchor)
            case ast.IfExp():
                self._nested(value.body, anchor)
                self._nested(value.orelse, anchor)
            case ast.Starred() | ast.NamedExpr() | ast.Await():
                self._nested(value.value, anchor)
            case ast.Name():
                self._nested_name(value, anchor)
            case ast.Call(func=ast.Name(id=name)) if name in _COPIES:
                for argument in value.args:
                    self._nested(argument, anchor)
                if name == "dict":
                    self._keywords(value, anchor)
            case ast.Call(func=ast.Attribute(value=source, attr="copy" | "items")):
                self._nested(source, anchor)
            case ast.Call(func=ast.Attribute(attr="dumps"), args=[source, *_]):
                self._nested(source, anchor)
            case ast.Call() if (function := self._target(value.func)) is not None:
                self._returned(function, nested=True)

    def _nested_name(self, use: ast.Name, anchor: ast.expr | ast.stmt) -> None:
        """Collect the field names of the dict, or of the dicts in the list, a value's name holds.

        A name some binding of which is a dict, and a ``**kwargs``, is read like the name of an
        ``extra``. For any other name the containers written in its bindings and added to it later
        are read.
        """
        owner = self._owner(use.id, anchor)
        kwargs = None if isinstance(owner, ast.Module) else owner.args.kwarg
        guard = f"nested {use.id} of {id(owner)}"
        if guard in self._active:
            return
        self._active.add(guard)
        uses = [n for n in ast.walk(owner) if isinstance(n, ast.Name) and n.id == use.id]
        values = [_bound_value(n, self.parents[n]) for n in uses if isinstance(n.ctx, ast.Store)]
        if any(_is_dict(v) for v in values) or (kwargs is not None and kwargs.arg == use.id):
            self._name(use, anchor)
        else:
            for value in values:
                if value is not None:
                    self._nested(value, value)
            for node in uses:
                loop = self.parents[node]
                if isinstance(loop, (ast.For, ast.comprehension)) and isinstance(
                    loop.iter, (ast.List, ast.Tuple)
                ):
                    self._nested(loop.iter, loop.iter)
                self._added(node)
        self._active.discard(guard)

    def _added(self, use: ast.Name) -> None:
        """Collect the field names of what one use of a name adds to the value it holds."""
        parent = self.parents[use]
        call = self.parents.get(parent)
        if isinstance(parent, ast.AugAssign) and parent.target is use:
            self._nested(parent.value, parent)
        elif isinstance(parent, ast.Subscript) and isinstance(parent.ctx, ast.Store):
            self._named(parent.slice)
            self._stored(parent)
        elif (
            isinstance(parent, ast.Attribute) and isinstance(call, ast.Call) and call.func is parent
        ):
            for argument in call.args:
                self._nested(argument, call)
            if parent.attr == "update":
                self._keywords(call, call)
            elif parent.attr in {"setdefault", "__setitem__"} and call.args:
                self._named(call.args[0])

    def _stored(self, target: ast.Subscript) -> None:
        """Collect the field names of the value a subscript store puts under its key."""
        statement = self.parents[target]
        if isinstance(statement, (ast.Assign, ast.AnnAssign, ast.AugAssign)) and statement.value:
            self._nested(statement.value, statement)

    def _returned(self, function: _Function, *, nested: bool = False) -> None:
        """Collect the field names of the dicts a function returns.

        :param function: A function of this module.
        :param nested: Whether the call is a value inside ``extra``, where a return that is no
            dict is not reported.
        """
        guard = f"returns {id(function)}"
        if guard in self._active:
            return
        self._active.add(guard)
        for node in scope_nodes(function.body):
            if (
                isinstance(node, ast.Return)
                and node.value is not None
                and not isinstance(node.value, ast.Constant)
            ):
                (self._nested if nested else self._fields)(node.value, node)
        self._active.discard(guard)

    def _owner(self, name: str, anchor: ast.AST) -> _Scope:
        """Return the scope a name belongs to: the nearest that binds it, or the module."""
        return next((s for s in self._chain(anchor) if _binds(s, name)), self.tree)

    def _name(self, expression: ast.Name, anchor: ast.expr | ast.stmt) -> None:
        """Collect the field names of the dict a name holds.

        The name belongs to the nearest enclosing function that binds it, or to the module.
        Every binding and every store in that scope counts, wherever it sits, so a rebinding
        in a branch or after the log call cannot hide keys.
        """
        name = expression.id
        owner = self._owner(name, anchor)
        guard = f"name {name} of {id(owner)}"
        if guard in self._active:
            return
        self._active.add(guard)
        if not self._uses(name, owner, expression, anchor):
            self._unread(expression, anchor)
        self._active.discard(guard)

    def _uses(
        self, name: str, owner: _Scope, expression: ast.Name, anchor: ast.expr | ast.stmt
    ) -> bool:
        """Read every binding of a name and every store into it in its owning scope.

        :return: Whether the name stands for a dict the resolver read. A parameter does not,
            except the ``**kwargs`` of a private function, read through its callers, and a
            name with no binding does not either.
        """
        found = False
        if not isinstance(owner, ast.Module):
            parameter = next((p for p in _parameters(owner) if p.arg == name), None)
            if parameter is not None:
                if isinstance(owner, ast.Lambda) or parameter is not owner.args.kwarg:
                    return False
                self._callers(owner, expression)
                found = True
        for use in ast.walk(owner):
            if not isinstance(use, ast.Name):
                if self._rebinds(use, name, owner):
                    self._unread(expression, anchor)
                    found = True
                continue
            if use.id != name:
                continue
            parent = self.parents[use]
            if isinstance(use.ctx, ast.Store):
                value = _bound_value(use, parent)
                if value is not None and _is_dict(value):
                    self._fields(value, value)
                else:
                    self._unread(expression, anchor)
                found = True
            elif isinstance(use.ctx, ast.Load):
                self._load(use, parent, expression, anchor)
        return found

    def _rebinds(self, node: ast.AST, name: str, owner: _Scope) -> bool:
        """Tell whether a node that is no plain name binds a name of a scope.

        A nested function does so after a ``global`` or ``nonlocal``. A method or an import in a
        class body binds an attribute of the class instead.
        """
        if not binds_name(node, name):
            return False
        around = self._around(node, (*_SCOPES, ast.ClassDef))
        return not isinstance(around, ast.ClassDef) and self._owner(name, around) is owner

    def _load(
        self, use: ast.Name, parent: ast.AST, expression: ast.Name, anchor: ast.expr | ast.stmt
    ) -> None:
        """Read one use of a dict name: a store adds a key, an unseen change is unresolved.

        ``name["a"]["b"]`` is followed to its end, and so is the result of a read such as
        ``name.get("a")``, so what happens to an item of the dict counts too.
        """
        node: ast.expr = use
        while isinstance(parent, ast.Subscript) and parent.value is node:
            if isinstance(parent.ctx, ast.Store):
                self._key(parent.slice, parent, anchor)
                self._stored(parent)
            if not isinstance(parent.ctx, ast.Load):
                return
            node, parent = parent, self.parents[parent]
        if isinstance(parent, ast.Attribute):
            if parent.attr not in _READ_METHODS:
                self._unread(expression, anchor)
                return
            node, parent = parent, self.parents[parent]
            if isinstance(parent, ast.Call) and parent.func is node:
                node, parent = parent, self.parents[parent]
        if not (_leaves_dict_alone(node, parent) or self._is_logged(node)):
            self._unread(expression, anchor)

    def _is_logged(self, use: ast.expr) -> bool:
        """Tell whether a use only puts the dict inside the value of an ``extra=``."""
        node = self.parents[use]
        while isinstance(node, (ast.Dict, ast.List, ast.Tuple, ast.IfExp, ast.BoolOp)) or (
            isinstance(node, ast.Call) and ast.unparse(node.func) == "dict"
        ):
            node = self.parents[node]
        return isinstance(node, ast.keyword) and node.arg == "extra"

    def _callers(self, function: _Function, expression: ast.Name) -> None:
        """Collect the keyword names callers pass to the ``**kwargs`` of a private function.

        A public function can be called from another module, which this walk does not read, so
        its ``**kwargs`` stay unresolved. So do those of a private function that nothing in the
        module calls, that is used as a value, whose name something else binds where it is used,
        or that an attribute of its name reaches through a receiver the walk cannot match (a
        subclass, ``other.f``). A keyword that names a parameter of the function does not reach
        ``**kwargs``.
        """
        if not function.name.startswith("_"):
            self._unread(expression, function)
            return
        guard = f"callers of {id(function)}"
        if guard in self._active:
            return
        self._active.add(guard)
        named = {p.arg for p in [*function.args.args, *function.args.kwonlyargs]}
        called = False
        for ref in ast.walk(self.tree):
            if not (
                isinstance(ref, (ast.Name, ast.Attribute)) and _called_name(ref) == function.name
            ):
                continue
            if (target := self._target(ref)) is not function:
                # In the body of its own class the bare name is the method too.
                around = self._around(ref, (*_SCOPES, ast.ClassDef))
                if isinstance(ref, ast.Attribute) or target is None or function in _body(around):
                    self._unread(expression, function)
                continue
            call = self.parents[ref]
            if not (isinstance(call, ast.Call) and call.func is ref):
                self._unread(expression, function)
                continue
            called = True
            for keyword in call.keywords:
                if keyword.arg is None:
                    self._fields(keyword.value, call)
                elif keyword.arg not in named:
                    self.keys.append((keyword.arg, keyword.value.lineno))
                    self._nested(keyword.value, call)
        if not called:
            self._unread(expression, function)
        self._active.discard(guard)


def _extra_keys(path: Path) -> list[tuple[str, int]]:
    """Collect every field name of an ``extra=`` argument in one module.

    :param path: Module to scan.
    :return: ``(key, line number)`` pairs, from literal dicts and from everything the resolver
        follows.
    """
    return _ExtraResolver(path).keys


def _unresolved_extras(path: Path) -> list[_Unresolved]:
    """Collect the ``extra`` expressions of one module whose field names cannot be read.

    :param path: Module to scan.
    :return: The expressions the resolver could not follow.
    """
    return _ExtraResolver(path).unresolved


def _api_modules() -> list[Path]:
    """Return every Python module under ``api/``."""
    return sorted(API_ROOT.rglob("*.py"))


def _forbidden_keys(path: Path) -> list[tuple[str, int]]:
    """Find the log field names of one module that name a credential or a raw identifier.

    :param path: Module to scan.
    :return: ``(key, line number)`` for each such name that is not in ``ALLOWED_KEYS``.
    """
    return [(key, lineno) for key, lineno in _extra_keys(path) if is_forbidden(key)]


def _unallowed_unresolved(path: Path) -> list[_Unresolved]:
    """Find the unresolved ``extra`` expressions of one module that nothing allows."""
    module = path.relative_to(API_ROOT).as_posix()
    unresolved = _unresolved_extras(path)
    places = Counter((module, found.function, found.expression) for found in unresolved)
    return [
        found
        for found in unresolved
        if (allowance := ALLOWED_UNRESOLVED.get(key := (module, found.function, found.expression)))
        is None
        or places[key] > allowance.places
    ]


@pytest.mark.parametrize("module", _api_modules(), ids=lambda p: str(p.relative_to(API_ROOT)))
def test_no_log_field_names_a_credential_or_raw_identifier(module):
    """
    GIVEN a module under api/
    WHEN its log fields are collected from literal ``extra={...}`` dicts, from ``extra=<name>``,
        from ``**`` spreads of names and of functions of the same module
    THEN none of them names a credential, a raw identifier or an unkeyed digest
    """
    # GIVEN/WHEN
    offenders = _forbidden_keys(module)

    # THEN
    assert not offenders, (
        f"{module.relative_to(API_ROOT)} logs forbidden field(s) {offenders}. "
        "Log an id, a keyed tag (api.auth.logging.hash_email), or a count instead. "
        "See the logging rules in docs/security.md."
    )


@pytest.mark.parametrize("module", _api_modules(), ids=lambda p: str(p.relative_to(API_ROOT)))
def test_every_extra_field_name_can_be_read(module):
    """
    GIVEN a module under api/
    WHEN the values of its ``extra=`` arguments and the ``**`` spreads inside them are resolved
    THEN each one is read, or is listed in ALLOWED_UNRESOLVED with the reason it is safe, so a
        field dict the guard cannot see never passes unnoticed
    """
    # GIVEN/WHEN
    offenders = _unallowed_unresolved(module)

    # THEN
    assert not offenders, (
        f"{module.relative_to(API_ROOT)} passes log fields the guard cannot read: "
        f"{[(f.function, f.expression, f.line) for f in offenders]}. Write the dict as a "
        "literal or as a local dict with constant keys, or add the (module, function, "
        "expression) to ALLOWED_UNRESOLVED in tests/unit/api/test_logging_pii.py with the "
        "number of places and the reason the fields are safe."
    )


def _stale_allowances() -> list[tuple[str, str, str]]:
    """Return the ALLOWED_UNRESOLVED entries that cover more places than still hold them."""
    places = Counter(
        (module.relative_to(API_ROOT).as_posix(), found.function, found.expression)
        for module in _api_modules()
        for found in _unresolved_extras(module)
    )
    return sorted(key for key, entry in ALLOWED_UNRESOLVED.items() if places[key] < entry.places)


def test_every_allowed_unresolved_entry_is_still_needed():
    """
    GIVEN the ALLOWED_UNRESOLVED entries
    WHEN the modules they name are resolved again
    THEN each entry still matches as many expressions as it says, so a fixed or moved
        expression leaves no stale allowance behind
    """
    # GIVEN/WHEN
    stale = _stale_allowances()

    # THEN
    assert stale == []
    assert all(entry.places > 0 and entry.reason.strip() for entry in ALLOWED_UNRESOLVED.values())


def test_every_allowed_key_is_still_logged():
    """
    GIVEN the ALLOWED_KEYS names
    WHEN every ``extra`` key under api/ is collected
    THEN each allowed name is still logged somewhere, so a renamed field leaves no stale entry
    """
    # GIVEN/WHEN
    logged = {key for module in _api_modules() for key, _ in _extra_keys(module)}

    # THEN
    assert logged >= ALLOWED_KEYS, f"stale ALLOWED_KEYS: {sorted(ALLOWED_KEYS - logged)}"


def test_an_allowance_silences_exactly_the_expression_it_names(tmp_path, monkeypatch):
    """
    GIVEN a tree with one unreadable ``extra`` and an entry that names another expression
    WHEN an entry names the module, function and expression that fail
    THEN the failure is reported until then, and the other entry stays stale
    """
    # GIVEN
    monkeypatch.setitem(globals(), "API_ROOT", tmp_path)
    module = tmp_path / "svc.py"
    module.write_text('def send(fields):\n    logger.info("m", extra=fields)\n', encoding="utf-8")
    other = ("svc.py", "send", "other")
    monkeypatch.setitem(ALLOWED_UNRESOLVED, other, _Allowance(1, "names a different expression"))

    # WHEN/THEN
    assert [found.expression for found in _unallowed_unresolved(module)] == ["fields"]
    assert _stale_allowances() == [other]
    monkeypatch.setitem(ALLOWED_UNRESOLVED, ("svc.py", "send", "fields"), _Allowance(1, "a reason"))
    assert _unallowed_unresolved(module) == []
    assert _stale_allowances() == [other]


def test_an_allowance_covers_no_more_places_than_it_says(tmp_path, monkeypatch):
    """
    GIVEN a function with one unreadable ``extra`` that an entry allows
    WHEN a second equal log call is added, on a line of its own or on the same one
    THEN both are reported until the entry counts two places, and an entry that counts more
        places than there are is stale
    """
    # GIVEN
    monkeypatch.setitem(globals(), "API_ROOT", tmp_path)
    module = tmp_path / "svc.py"
    call = 'logger.info("m", extra=fields)'
    key = ("svc.py", "send", "fields")
    monkeypatch.setitem(ALLOWED_UNRESOLVED, key, _Allowance(1, "a reason"))
    module.write_text(f"def send(fields):\n    {call}\n", encoding="utf-8")
    assert _unallowed_unresolved(module) == []

    for second in (f"\n    {call}", f"; {call}"):
        # WHEN
        module.write_text(f"def send(fields):\n    {call}{second}\n", encoding="utf-8")

        # THEN
        assert len(_unallowed_unresolved(module)) == 2
    monkeypatch.setitem(ALLOWED_UNRESOLVED, key, _Allowance(2, "a reason"))
    assert _unallowed_unresolved(module) == []
    assert _stale_allowances() == []
    monkeypatch.setitem(ALLOWED_UNRESOLVED, key, _Allowance(3, "a reason"))
    assert _stale_allowances() == [key]


def test_the_guard_actually_catches_a_bad_key(tmp_path):
    """
    GIVEN a module that logs a raw password field
    WHEN its extra keys are collected
    THEN the check of forbidden names flags it, with its line, and not the harmless field

    Without this the parametrised test above would pass just as happily if
    ``_extra_keys`` or ``_forbidden_keys`` silently returned nothing.
    """
    # GIVEN
    module = tmp_path / "bad.py"
    module.write_text(
        'logger.info("oops", extra={"event": "login", "password": pw})\n',
        encoding="utf-8",
    )

    # WHEN
    keys = [key for key, _ in _extra_keys(module)]

    # THEN
    assert "event" in keys
    assert _forbidden_keys(module) == [("password", 1)]


def test_the_guard_reads_real_log_calls():
    """
    GIVEN the request-logging middleware, which is known to log via ``extra``
    WHEN its extra keys are collected
    THEN the known field names are found

    Guards against the AST walk silently matching nothing, which would make the
    parametrised test vacuous across the whole package.
    """
    # GIVEN/WHEN
    keys = {key for key, _ in _extra_keys(API_ROOT / "middleware" / "request_logging.py")}

    # THEN
    assert {"request_id", "method", "path", "status_code", "duration_ms"} <= keys


def _write(tmp_path: Path, source: str) -> Path:
    """Write a planted module into a temporary directory and return its path."""
    module = tmp_path / "planted.py"
    module.write_text(source, encoding="utf-8")
    return module


@pytest.mark.parametrize(
    ("source", "key"),
    [
        pytest.param(
            'def work(pw):\n    fields = {"event": "x", "password": pw}\n'
            '    logger.info("m", extra=fields)\n',
            "password",
            id="extra-name",
        ),
        pytest.param(
            'def work(t):\n    fields = {"token": t}\n'
            '    logger.info("m", extra={"event": "x", **fields})\n',
            "token",
            id="spread-name",
        ),
        pytest.param(
            'def work(t):\n    fields: dict[str, object] = {"event": "x"}\n'
            '    fields["api_key"] = t\n    logger.info("m", extra=fields)\n',
            "api_key",
            id="subscript-store",
        ),
        pytest.param(
            'def work(t):\n    fields = {"event": "x"}\n    if t:\n        fields = {"cookie": t}\n'
            '    logger.info("m", extra=fields)\n',
            "cookie",
            id="a-branch-that-rebinds-the-name",
        ),
        pytest.param(
            'def helper(e):\n    out = {}\n    out["secret"] = 1\n    return out\n\n\n'
            'def work(e):\n    logger.info("m", extra={"event": "x", **helper(e)})\n',
            "secret",
            id="spread-helper-with-a-store",
        ),
        pytest.param(
            'def helper(e):\n    return {"credential": 1}\n\n\n'
            'def work(e):\n    logger.info("m", extra={"event": "x", **helper(e)})\n',
            "credential",
            id="spread-helper-returning-a-literal",
        ),
        pytest.param(
            'def helper(e):\n    return {"digest": 1}\n\n\n'
            'def work(e):\n    logger.info("m", extra=helper(e))\n',
            "digest",
            id="extra-helper",
        ),
        pytest.param(
            "def _log(reason, **fields):\n"
            '    logger.info("m", extra={"event": "x", **fields})\n\n\n'
            'def work(t):\n    _log("r", password=t)\n',
            "password",
            id="kwargs-of-a-private-function",
        ),
        pytest.param(
            'FIELDS = {"authorization": 1}\n\n\ndef work():\n    logger.info("m", extra=FIELDS)\n',
            "authorization",
            id="module-level-dict",
        ),
        pytest.param(
            'def work(t):\n    inner = {"token": t}\n    outer = {"event": "x", **inner}\n'
            '    logger.info("m", extra=outer)\n',
            "token",
            id="spread-in-a-resolved-dict",
        ),
        pytest.param(
            'def work(t):\n    fields = {"cookie": t}\n    if t:\n        fields = {"event": "x"}\n'
            '    logger.info("m", extra=fields)\n',
            "cookie",
            id="the-forbidden-dict-is-bound-first",
        ),
        pytest.param(
            'def work(items):\n    fields = {"event": "x"}\n    for t in items:\n'
            '        logger.info("m", extra=fields)\n        fields = {"password": t}\n',
            "password",
            id="a-rebinding-after-the-call-in-a-loop",
        ),
        pytest.param(
            'def work(t):\n    fields = {"token": t}\n    fields = {**fields, "event": "x"}\n'
            '    logger.info("m", extra=fields)\n',
            "token",
            id="a-dict-that-spreads-its-own-name",
        ),
        pytest.param(
            'def outer(t):\n    fields = {"token": t}\n\n    def inner():\n'
            '        logger.info("m", extra=fields)\n',
            "token",
            id="closure-reads-the-enclosing-binding",
        ),
        pytest.param(
            'FIELDS = {"event": "x"}\nFIELDS["password"] = 1\n\n\ndef work():\n'
            '    logger.info("m", extra=FIELDS)\n',
            "password",
            id="module-level-store-at-module-level",
        ),
        pytest.param(
            'FIELDS = {"event": "x"}\n\n\ndef setup(t):\n    FIELDS["token"] = t\n\n\n'
            'def work():\n    logger.info("m", extra=FIELDS)\n',
            "token",
            id="module-level-store-inside-a-function",
        ),
        pytest.param(
            'def _a(n):\n    return {"event": "a", **_b(n)}\n\n\ndef _b(n):\n'
            '    return {"password": n, **_a(n)}\n\n\n'
            'def work(n):\n    logger.info("m", extra=_a(n))\n',
            "password",
            id="mutually-recursive-helpers",
        ),
        pytest.param(
            'def _a(**fields):\n    _b(**fields)\n    logger.info("m", extra=fields)\n\n\n'
            "def _b(**fields):\n    _a(**fields)\n\n\n"
            "def work(t):\n    _a(password=t)\n",
            "password",
            id="mutually-recursive-private-kwargs",
        ),
    ],
)
def test_a_forbidden_key_behind_a_name_or_a_spread_is_found(tmp_path, source, key):
    """
    GIVEN a module whose log call takes its fields from a name, a spread of a name, a store
        into a dict, a closure, a module-level dict, a helper of the same module or the **kwargs
        of a private function, and a forbidden key sits in that dict
    WHEN the guard resolves the extra fields
    THEN the forbidden key is flagged and nothing is left unresolved
    """
    # GIVEN
    module = _write(tmp_path, source)

    # WHEN
    keys = [name for name, _ in _extra_keys(module)]

    # THEN
    assert key in keys
    assert is_forbidden(key)
    assert _unresolved_extras(module) == []


def _logging(value: str, before: str = "") -> str:
    """Return a module that logs a value under ``context``, after some statements."""
    lines = [f"    {line}\n" for line in before.splitlines()]
    call = f'    logger.info("m", extra={{"event": "x", "context": {value}}})\n'
    return "".join(["def work(p):\n", *lines, call])


_LOG_FIELDS = '    logger.info("m", extra=fields)\n'
_NESTED_KEYS = {
    "dict": _logging('{"password": p}'),
    "dict-three-levels-down": _logging('{"a": {"b": {"password": p}}}'),
    "list": _logging('[{"n": 1}, {"password": p}]'),
    "tuple": _logging('({"password": p},)'),
    "list-comprehension": _logging('[{"password": q} for q in p]'),
    "list-comprehension-over-a-list": _logging('[q for q in [{"password": p}] if q]'),
    "generator": _logging('tuple({"password": q} for q in p)'),
    "dict-comprehension-value": _logging('{"a": {"password": q} for q in p}'),
    "starred-item": _logging('[*[{"password": p}]]'),
    "condition": _logging('{"password": p} if p else None'),
    "condition-else": _logging('None if p else {"password": p}'),
    "assignment-expression": _logging('(made := {"password": p})'),
    "async-helper": 'async def helper(p):\n    return {"password": p}\n\n\n'
    + _logging("await helper(p)"),
    "loop-name-over-a-tuple": _logging("row", 'for row in ({"password": p},):\n    pass'),
    "loop-name": _logging("row", 'for row in [{"password": p}]:\n    pass'),
    "or": _logging('None or {"password": p}'),
    "union": _logging('{"a": 1} | {"password": p}'),
    "dict-call": _logging("dict(password=p)"),
    "dict-call-with-a-dict-inside": _logging('dict(a={"password": p})'),
    "dict-call-with-an-argument": _logging("dict(p, password=p)"),
    "spread": _logging("{**inner}", 'inner = {"password": p}'),
    "name": _logging("inner", 'inner = {"password": p}'),
    "name-with-a-store": _logging("inner", 'inner = {}\ninner["password"] = p'),
    "name-in-a-list": _logging("[inner]", 'inner = {"password": p}'),
    "name-in-a-tuple": _logging("(inner,)", 'inner = {"password": p}'),
    "name-in-a-condition": _logging("inner if p else None", 'inner = {"password": p}'),
    "name-in-an-or": _logging("p or inner", 'inner = {"password": p}'),
    "name-in-a-copy": _logging("dict(inner)", 'inner = {"password": p}'),
    "copy-of-a-name": _logging("inner.copy()", 'inner = {"password": p}'),
    "list-name": _logging("rows", 'rows = [{"password": p}]'),
    "list-name-with-an-append": _logging("rows", 'rows = []\nrows.append({"password": p})'),
    "list-name-with-an-addition": _logging("rows", 'rows = []\nrows += [{"password": p}]'),
    "list-name-with-an-item-store": _logging("rows", 'rows = [None]\nrows[0] = {"password": p}'),
    "list-name-with-a-setitem-call": _logging(
        "rows", 'rows = [None]\nrows.__setitem__(0, {"password": p})'
    ),
    "call-result-with-an-update": _logging("made", "made = build()\nmade.update(password=p)"),
    "call-result-with-a-setdefault": _logging(
        "made", 'made = build()\nmade.setdefault("password", p)'
    ),
    "call-result-with-a-setitem-call": _logging(
        "made", 'made = build()\nmade.__setitem__("password", p)'
    ),
    "json-text-of-a-dict": _logging('json.dumps({"a": {"password": p}})'),
    "items-of-a-dict": _logging('list({"password": p}.items())'),
    "copy-of-a-dict": _logging('{"password": p}.copy()'),
    "store-into-a-parameter": _logging("p", 'p["password"] = 1'),
    "helper": 'def helper(p):\n    return [{"password": p}]\n\n\n' + _logging("helper(p)"),
    "module-level-name": 'INNER = {"password": 1}\n\n\n' + _logging("INNER"),
    "store-of-a-dict": 'def work(p):\n    fields = {"event": "x"}\n'
    '    fields["context"] = {"password": p}\n' + _LOG_FIELDS,
    "store-two-levels-down": 'def work(p):\n    fields = {"event": "x", "context": {}}\n'
    '    fields["context"]["password"] = p\n' + _LOG_FIELDS,
    "keyword-of-a-private-function": f"def _log(**fields):\n{_LOG_FIELDS}\n\n"
    'def work(p):\n    _log(context={"password": p})\n',
    "kwargs-of-a-private-function": 'def _log(**fields):\n    logger.info("m", extra={"a": fields})\n'
    "\n\ndef work(p):\n    _log(password=p)\n",
    "extra-is-a-dict-call": 'def work(p):\n    logger.info("m", extra=dict(event="x", password=p))\n',
    "extra-name-is-a-dict-call": "def work(p):\n    fields = dict(password=p)\n" + _LOG_FIELDS,
}


@pytest.mark.parametrize("source", _NESTED_KEYS.values(), ids=_NESTED_KEYS)
def test_a_forbidden_key_nested_in_a_value_is_found(tmp_path, source):
    """
    GIVEN a log call with a forbidden key inside a dict that is itself a value: in a literal, a
        list, a comprehension, a ``dict(...)`` call, a name, a helper or a keyword of a private
        function
    WHEN the guard resolves the extra fields
    THEN the key is flagged and nothing is left unresolved
    """
    # GIVEN
    module = _write(tmp_path, source)

    # WHEN/THEN
    assert {key for key, _ in _forbidden_keys(module)} == {"password"}
    assert _unresolved_extras(module) == []


def test_a_nested_value_of_unknown_shape_is_left_to_the_run_time_check(tmp_path):
    """
    GIVEN values that are a parameter, an attribute, a call into another module, a count of a
        list of dicts, a condition on one, a call that only takes a dict, a key of a dict in a
        loop and an attribute of a name that another call takes beside a dict
    WHEN the guard resolves the extra fields
    THEN only the names in sight are collected and nothing is reported, since
        ``tests/guards/log_field_guard.py`` reads such values on the emitted record
    """
    # GIVEN
    module = _write(
        tmp_path,
        "def work(p, item):\n"
        '    rows = [{"token": p}]\n'
        '    audit(item.id, {"token": p})\n'
        '    for key in {"token": 1}:\n'
        '        logger.info("m", extra={"key": key, "item": item, "ok": verify({"token": p})})\n'
        '    logger.info("m", extra={"a": p, "b": item.data, "c": other.build(p),\n'
        '                            "d": len(rows), "e": 1 if rows else 0})\n',
    )

    # WHEN/THEN
    keys = {key for key, _ in _extra_keys(module)}
    assert keys == {"a", "b", "c", "d", "e", "key", "item", "ok"}
    assert _unresolved_extras(module) == []


@pytest.mark.parametrize(
    ("source", "keys"),
    [
        pytest.param(
            "def _log(*, reason, **fields):\n"
            '    logger.info("m", extra={"event": "x", **fields})\n\n\n'
            'def work():\n    _log(reason="r", user=1)\n',
            {"event", "user"},
            id="a-keyword-that-names-a-parameter-is-not-a-field",
        ),
        pytest.param(
            'class Other:\n    def helper(self):\n        return {"password": 1}\n\n\n'
            'def helper():\n    return {"event": "x"}\n\n\n'
            'def work():\n    logger.info("m", extra=helper())\n',
            {"event"},
            id="a-bare-name-is-the-module-function-not-a-method",
        ),
        pytest.param(
            'class Sender:\n    def helper(self):\n        return {"token": 1}\n\n'
            '    def work(self):\n        logger.info("m", extra=self.helper())\n\n\n'
            'def helper():\n    return {"event": "x"}\n',
            {"token"},
            id="self-dot-name-is-a-method-of-the-class",
        ),
        pytest.param(
            'def fields():\n    fields = {"event": "x"}\n    logger.info("m", extra=fields)\n',
            {"event"},
            id="a-dict-named-like-its-function",
        ),
        pytest.param(
            'fields = {"event": "x"}\n\n\nclass Form:\n    def fields(self):\n        pass\n\n\n'
            'def work():\n    logger.info("m", extra=fields)\n',
            {"event"},
            id="a-method-of-the-same-name-is-another-thing",
        ),
        pytest.param(
            'def helper():\n    return {"event": "x"}\n\n\n'
            "def work(more=helper()):\n    def helper():\n"
            '        return {"token": 1}\n\n    logger.info("m", extra=helper())\n',
            {"token"},
            id="the-nearest-definition-wins",
        ),
        pytest.param(
            'def work():\n    fields = {"event": "x", "count": 0}\n'
            '    fields["count"] += len(fields)\n    fields["count"]\n    fields.get("count")\n    assert fields\n    assert not fields\n'
            "    while fields:\n        break\n    for key in fields:\n        pass\n"
            "    len(fields.keys()), len(fields.values()), list(fields.items())\n"
            "    [*fields], list(fields), sorted(fields), reversed(fields), tuple(fields)\n"
            '    if fields:\n        logger.info("m", extra=fields)\n'
            '    if fields["count"] > 1:\n        return fields\n'
            "    return [key for key in fields]\n",
            {"event", "count"},
            id="reads-that-leave-the-dict-alone",
        ),
    ],
)
def test_a_call_or_keyword_is_matched_to_the_right_definition(tmp_path, source, keys):
    """
    GIVEN a module function and a method or a nested function of the same name, a dict named
        like a function or a method, or a keyword-only parameter
    WHEN the guard resolves the extra fields
    THEN a bare name reads the module function, ``self.name`` the method, and a keyword that
        names a parameter is not a field
    """
    # GIVEN
    module = _write(tmp_path, source)

    # WHEN
    found = {key for key, _ in _extra_keys(module)}

    # THEN
    assert found == keys
    assert _unresolved_extras(module) == []


@pytest.mark.parametrize(
    ("source", "expression"),
    [
        pytest.param(
            'def work(**kwargs):\n    logger.info("m", extra=kwargs)\n',
            "kwargs",
            id="kwargs-of-a-public-function",
        ),
        pytest.param(
            'def work(fields):\n    logger.info("m", extra=fields)\n', "fields", id="parameter"
        ),
        pytest.param(
            'def work(e):\n    logger.info("m", extra={"event": "x", **e.fields})\n',
            "e.fields",
            id="attribute-spread",
        ),
        pytest.param(
            'def work(items):\n    logger.info("m", extra={k: 1 for k in items})\n',
            "{k: 1 for k in items}",
            id="comprehension",
        ),
        pytest.param(
            'def work():\n    logger.info("m", extra={"event": "x", **other_module.fields()})\n',
            "other_module.fields()",
            id="call-into-another-module",
        ),
        pytest.param(
            'def work():\n    logger.info("m", extra={"event": "x", **build()})\n',
            "build()",
            id="call-with-no-definition-in-the-module",
        ),
        pytest.param(
            'def work(name):\n    logger.info("m", extra={name: 1})\n', "name", id="computed-key"
        ),
        pytest.param(
            'def work(more):\n    fields = {"event": "x"}\n    fields.update(more)\n'
            '    logger.info("m", extra=fields)\n',
            "fields",
            id="update",
        ),
        pytest.param(
            'def work(more):\n    fields = {"event": "x"}\n    fields |= more\n'
            '    logger.info("m", extra=fields)\n',
            "fields",
            id="augmented-assignment",
        ),
        pytest.param(
            'def work(more):\n    fields = {"event": "x"}\n    fields[more] = 1\n'
            '    logger.info("m", extra=fields)\n',
            "fields[more]",
            id="computed-key-store",
        ),
        pytest.param(
            'def work(more):\n    fields = dict(more)\n    logger.info("m", extra=fields)\n',
            "fields",
            id="name-bound-to-a-call",
        ),
        pytest.param(
            'def work(pairs):\n    for fields in pairs:\n        logger.info("m", extra=fields)\n',
            "fields",
            id="loop-variable",
        ),
        pytest.param(
            'def work(a):\n    fields, other = a\n    logger.info("m", extra=fields)\n',
            "fields",
            id="tuple-unpack",
        ),
        pytest.param(
            'def _log(**fields):\n    logger.info("m", extra=fields)\n\n\n'
            "def work(more):\n    _log(**more)\n",
            "more",
            id="private-kwargs-called-with-an-unreadable-spread",
        ),
        pytest.param(
            'def work(fields=None):\n    if fields is None:\n        fields = {"event": "x"}\n'
            '    logger.info("m", extra=fields)\n',
            "fields",
            id="parameter-that-is-also-rebound",
        ),
        pytest.param(
            'def work(t):\n    fields = {"event": "x"}\n    alias = fields\n'
            '    alias["password"] = t\n    logger.info("m", extra=fields)\n',
            "fields",
            id="alias",
        ),
        pytest.param(
            'def work(t):\n    fields = {"event": "x"}\n    enrich(fields)\n'
            '    logger.info("m", extra=fields)\n',
            "fields",
            id="passed-to-a-call",
        ),
        pytest.param(
            'def work(p):\n    with p as fields:\n        logger.info("m", extra=fields)\n',
            "fields",
            id="with-target",
        ),
        pytest.param(
            'def work(more):\n    fields = {"event": "x"}\n    logger.info("m", extra=fields)\n'
            "    for fields in more:\n        pass\n",
            "fields",
            id="a-loop-rebinds-it-after-the-call",
        ),
        pytest.param(
            'def work(t):\n    fields = {"event": "x"}\n    logger.info("m", extra=fields)\n'
            "    fields = build(t)\n",
            "fields",
            id="a-later-binding-that-is-not-a-dict",
        ),
        pytest.param(
            'def work(kw):\n    logger.info("m", **kw)\n', "kw", id="spread-into-a-log-call"
        ),
        pytest.param(
            'def work(t):\n    fields = {"event": "x"}\n'
            '    logger.info("m", **{"extra": fields})\n',
            "{'extra': fields}",
            id="extra-inside-a-spread-into-a-log-call",
        ),
        pytest.param(
            'def work(t):\n    fields = {"event": "x"}\n    fields.setdefault("password", t)\n'
            '    logger.info("m", extra=fields)\n',
            "fields",
            id="setdefault",
        ),
        pytest.param(
            "class Base:\n    def _log(self, **fields):\n"
            '        logger.info("m", extra={"event": "x", **fields})\n\n'
            '    def go(self):\n        self._log(reason="r")\n\n\n'
            "class Child(Base):\n    def go(self, t):\n        self._log(password=t)\n",
            "fields",
            id="private-kwargs-reached-through-a-subclass",
        ),
        pytest.param(
            'def _log(**fields):\n    logger.info("m", extra=fields)\n',
            "fields",
            id="private-kwargs-with-no-caller",
        ),
        pytest.param(
            "from functools import partial\n\n\ndef _log(**fields):\n"
            '    logger.info("m", extra=fields)\n\n\nlog = partial(_log, event="x")\n',
            "fields",
            id="private-kwargs-used-through-partial",
        ),
        pytest.param(
            'def _log(**fields):\n    logger.info("m", extra=fields)\n\n\nHANDLERS = [_log]\n',
            "fields",
            id="private-kwargs-used-as-a-value",
        ),
    ],
)
def test_an_extra_that_cannot_be_read_is_reported(tmp_path, source, expression):
    """
    GIVEN a log call whose fields come from a parameter, an attribute, a comprehension, a call
        into another module, a computed key, a dict changed by update, |= or a computed store,
        a name bound by a call, a loop, a tuple or ``with``, a parameter that is also rebound,
        a dict that is aliased, passed to a call or changed by setdefault, a ``**`` spread into the
        log call, a private function's **kwargs with no caller, used as a value or reached through
        a receiver the guard cannot match (a subclass), or an unreadable spread passed
        to a private function's **kwargs
    WHEN the guard resolves the extra fields
    THEN it reports the expression as unresolved instead of passing it
    """
    # GIVEN
    module = _write(tmp_path, source)

    # WHEN
    unresolved = _unresolved_extras(module)

    # THEN
    assert expression in {found.expression for found in unresolved}


_FIELDS = 'FIELDS = {"event": "x"}\n\n\n'
_LOG = 'logger.info("m", extra=FIELDS)\n'
_HELPER = 'def helper():\n    return {"event": "x"}\n\n\n'
_CALL = 'logger.info("m", extra=helper())\n'
_SENDER = (
    f"class Sender:\n    def _log(self, **fields):\n    {_LOG_FIELDS}\n"
    '    def go(self):\n        self._log(reason="r")\n\n'
)
_UNREADABLE = {
    # A change of the dict that is no plain store.
    "setitem-call": ("fields", 'fields.__setitem__("password", p)'),
    "ior-call": ("fields", 'fields.__ior__({"password": p})'),
    "update-of-a-nested-dict": ("fields", 'fields["context"].update(p)'),
    "a-method-taken-as-a-value": ("fields", "put = fields.update"),
    "an-item-bound-to-a-name": ("fields", 'inner = fields["context"]'),
    "a-shallow-copy": ("fields", "other = dict(fields)"),
    "an-item-read-with-get": ("fields", 'inner = fields.get("context")'),
    "an-item-passed-to-a-call": ("fields", 'fill(fields["context"], p)'),
    # A key or a spread at depth that the source does not name.
    "nested-computed-key": ("p", _logging("{p: 1}")),
    "nested-comprehension-key": ("n", _logging("{n: 1 for n in p}")),
    "nested-spread-of-a-parameter": ("p", _logging("{**p}")),
    "nested-name-changed-by-update": ("inner", _logging("inner", "inner = {}\ninner.update(p)")),
    "nested-kwargs-of-a-public-function": (
        "kwargs",
        'def work(**kwargs):\n    logger.info("m", extra={"context": kwargs})\n',
    ),
    # Another binding of the name of a module-level dict.
    "lambda-parameter": ("FIELDS", f"{_FIELDS}work = lambda FIELDS: {_LOG}"),
    "lambda-kwargs": ("FIELDS", f"{_FIELDS}work = lambda **FIELDS: {_LOG}"),
    "function-parameter": ("FIELDS", f"{_FIELDS}def work(FIELDS):\n    {_LOG}"),
    "import-as": (
        "FIELDS",
        f"{_FIELDS}def work():\n    from other import fields as FIELDS\n\n    {_LOG}",
    ),
    "import-as-at-module-level": (
        "FIELDS",
        f"{_FIELDS}from other import fields as FIELDS\n\n\ndef work():\n    {_LOG}",
    ),
    "import-as-behind-a-global": (
        "FIELDS",
        f"{_FIELDS}def setup():\n    global FIELDS\n    from other import fields as FIELDS\n\n\n"
        f"def work():\n    {_LOG}",
    ),
    "import-of-a-package": (
        "FIELDS",
        f"{_FIELDS}def work():\n    import FIELDS.other\n\n    {_LOG}",
    ),
    "import-of-the-name": ("FIELDS", f"from other import FIELDS\n\n\ndef work():\n    {_LOG}"),
    "star-import": ("FIELDS", f"{_FIELDS}from other import *\n\n\ndef work():\n    {_LOG}"),
    "except-as-at-module-level": (
        "FIELDS",
        f"{_FIELDS}try:\n    run()\nexcept ValueError as FIELDS:\n    {_LOG}",
    ),
    **{
        f"match-{pattern}": (
            "FIELDS",
            f"{_FIELDS}def work(t):\n    match t:\n        case {pattern}:\n            {_LOG}",
        )
        for pattern in ("FIELDS", '{"a": _} as FIELDS', "{**FIELDS}", "[_, *FIELDS]")
    },
    # Another binding of the name of a helper.
    "parameter-over-a-helper": ("helper()", f"{_HELPER}def work(helper):\n    {_CALL}"),
    "default-over-a-helper": ("helper()", f"{_HELPER}def work(helper=helper):\n    {_CALL}"),
    "lambda-parameter-over-a-helper": ("helper()", f"{_HELPER}work = lambda helper: {_CALL}"),
    "import-over-a-helper": (
        "helper()",
        f"{_HELPER}def work():\n    from other import helper\n\n    {_CALL}",
    ),
    "class-over-a-helper": (
        "helper()",
        f"{_HELPER}def work():\n    class helper(dict):\n        pass\n\n    {_CALL}",
    ),
    "helper-that-is-rebound": (
        "helper()",
        f"{_HELPER}helper = wrap(helper)\n\n\ndef work():\n    {_CALL}",
    ),
    "helper-that-is-bound-before": (
        "helper()",
        f"helper = None\n\n\n{_HELPER}def work():\n    {_CALL}",
    ),
    "private-function-over-a-loop-name": (
        "fields",
        f"def _log(**fields):\n{_LOG_FIELDS}\n\ndef work():\n    _log(user_id=1)\n\n\n"
        "def later(rows, p):\n    names = [_log for _log in rows]\n    _log(password=p)\n",
    ),
    # A private method used by its bare name in the body of its class.
    "method-beside-one-of-its-name-in-another-class": (
        "fields",
        f"{_SENDER}\nclass Other:\n    def _log(self, **more):\n        pass\n\n"
        "    def go(self, p):\n        self._log(password=p)\n",
    ),
    "method-aliased-in-its-class": ("fields", f"{_SENDER}    alias = _log\n"),
    "method-aliased-beside-a-function-of-its-name": (
        "fields",
        f"def _log():\n    pass\n\n\n{_SENDER}    alias = _log\n",
    ),
    "method-as-a-decorator-beside-a-function-of-its-name": (
        "fields",
        f"def _log():\n    pass\n\n\n{_SENDER}    @_log\n    def later(self):\n        pass\n",
    ),
    "method-in-a-list-of-its-class": ("fields", f"{_SENDER}    HANDLERS = [_log]\n"),
    "method-as-a-default-in-its-class": (
        "fields",
        f"{_SENDER}    def later(self, log=_log):\n        log(self, password=1)\n",
    ),
    "method-as-a-decorator-in-its-class": (
        "fields",
        f"{_SENDER}    @_log\n    def later(self):\n        pass\n",
    ),
}


@pytest.mark.parametrize(("expression", "source"), _UNREADABLE.values(), ids=_UNREADABLE)
def test_a_change_a_deep_key_or_a_hidden_name_is_reported(tmp_path, expression, source):
    """
    GIVEN a dict changed by a call that is not a known read, a computed key or an unreadable
        spread at depth, a dict or a helper whose name something else binds, or a private method
        with **kwargs used by its bare name in the body of its class
    WHEN the guard resolves the extra fields
    THEN it reports the expression as unresolved instead of passing it
    """
    # GIVEN
    if "\n" not in source:
        source = f'def work(p):\n    fields = {{"context": {{}}}}\n    {source}\n{_LOG_FIELDS}'
    module = _write(tmp_path, source)

    # WHEN
    unresolved = _unresolved_extras(module)

    # THEN
    assert expression in {found.expression for found in unresolved}


def test_an_unresolved_extra_is_named_by_module_function_and_expression(tmp_path):
    """
    GIVEN a method whose log call spreads a parameter, and an ALLOWED_UNRESOLVED-style key
    WHEN the unresolved expression is read
    THEN it carries the qualified function name and the source text, with no line in the key
    """
    # GIVEN
    module = _write(
        tmp_path,
        'class Sender:\n    def send(self, fields):\n        logger.info("m", extra=fields)\n',
    )

    # WHEN
    found = _unresolved_extras(module)

    # THEN
    assert [(f.function, f.expression, f.line) for f in found] == [("Sender.send", "fields", 3)]


def test_a_resolved_extra_and_a_constant_config_are_not_unresolved(tmp_path):
    """
    GIVEN a module with a pydantic config ``extra="forbid"``, a literal extra, an extra name
        bound to a literal and a spread of a local helper
    WHEN the guard resolves the extra fields
    THEN nothing is reported as unresolved and every constant key is collected
    """
    # GIVEN
    module = _write(
        tmp_path,
        "class Model:\n"
        '    model_config = ConfigDict(extra="forbid")\n'
        "\n\n"
        "def helper():\n"
        '    return {"b": 1}\n'
        "\n\n"
        "def work():\n"
        '    fields = {"c": 1}\n'
        '    logger.info("m", extra={"a": 1, **helper(), **fields})\n',
    )

    # WHEN
    keys = {key for key, _ in _extra_keys(module)}

    # THEN
    assert keys == {"a", "b", "c"}
    assert _unresolved_extras(module) == []


def test_the_resolver_reads_the_real_storage_and_startup_fields():
    """
    GIVEN the storage service, which spreads **_gateway_error_fields(exc) into extra, and
        api/main.py, which spreads the local dict ``lifecycle``
    WHEN their extra field names are collected
    THEN s3_error_code and s3_http_status come from the helper's stores, api_version and
        environment come from the local dict, and the literal keys are there too, so the
        resolver cannot silently stop following spreads
    """
    # GIVEN/WHEN
    storage = {
        key
        for key, _ in _extra_keys(
            API_ROOT / "services" / "storage" / "railway_bucket_storage_service.py"
        )
    }
    main = {key for key, _ in _extra_keys(API_ROOT / "main.py")}

    # THEN
    assert {"s3_error_code", "s3_http_status", "event", "key", "duration_ms"} <= storage
    assert {"api_version", "environment", "event"} <= main


def test_the_resolver_reads_the_kwargs_of_the_real_private_helpers():
    """
    GIVEN the token and throttle modules, whose private helpers take **fields and spread them
        into extra
    WHEN their extra field names are collected
    THEN the keyword names their callers pass are found, so the spread is not an unread hole
    """
    # GIVEN/WHEN
    turnstile = {key for key, _ in _extra_keys(API_ROOT / "services" / "turnstile_service.py")}
    jwt = {key for key, _ in _extra_keys(API_ROOT / "auth" / "jwt.py")}

    # THEN
    assert {"token_action", "token_hostname", "error_codes", "reason", "action"} <= turnstile
    assert {"reason", "event"} <= jwt
