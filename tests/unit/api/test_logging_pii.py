"""Static guard against personal data reaching the logs.

Every log record in ``api/`` carries its structured context through ``extra={...}``,
so the keys of those dict literals are the complete list of field names the drain can
ever receive. This walks the package's syntax tree and fails on a key that names a
credential or a raw identifier, which keeps the rule from depending on a reviewer
noticing it. ``docs/security.md`` states the rule; this enforces it.

The check is deliberately about *names*, not values: a field called ``password`` is
wrong whatever it holds, and a keyed tag like ``email_hash`` is fine even though it
derives from an address.

The keys come from more than the literal ``extra={...}``. The resolver follows

* ``extra=<name>`` and ``{**name}``: every binding of the name and every constant-key store
  ``name["key"] = ...`` in the scope that owns the name (the nearest enclosing function that
  binds it, or the module), wherever they sit in it, nested functions included;
* ``{**helper(...)}`` and ``extra=helper(...)``: the keys of the dicts the function returns,
  where ``helper`` is a function of the same module or a method reached as ``self.helper``;
* ``{**fields}`` where ``fields`` is the ``**fields`` parameter of a private function: the
  keyword names its callers in the same module pass, and the spreads they pass in turn.

What it cannot follow it reports as unresolved: a parameter other than the ``**kwargs`` of a
private function, an attribute, a call into another module, a comprehension, a computed key, a
name rebound by a loop, a tuple or ``with``, a dict that is bound to another name, passed to a
call or changed by ``update``, ``setdefault`` or ``|=``, a private function that nothing calls,
that is used as a value or that is reached through an attribute it cannot match, and a ``**`` spread into a log
call. Only the top-level keys of ``extra`` are read. An unresolved expression fails
``test_every_extra_field_name_can_be_read`` unless it is in ``ALLOWED_UNRESOLVED`` with the
reason it is safe.
"""

import ast
from pathlib import Path
from typing import NamedTuple

import pytest

from tests.shared.ast_scopes import scope_nodes

API_ROOT = Path(__file__).resolve().parents[3] / "api"

_Function = ast.FunctionDef | ast.AsyncFunctionDef
_Scope = _Function | ast.Module
_FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)

# Methods of a logger. A ``**`` spread into one of these calls can carry ``extra``.
LOG_METHODS = frozenset(
    {"debug", "info", "warning", "warn", "error", "exception", "critical", "fatal", "log"}
)

# Field names that must never appear as an ``extra`` key. Substring matching, so
# ``reset_token`` and ``api_key`` are caught by ``token`` and ``api_key`` alike. The list
# covers the credentials and addresses of the never-logged list of ``docs/security.md`` and
# further identifier name parts.
FORBIDDEN_KEY_PARTS = (
    "password",
    "passwd",
    "pwd",
    "token",
    "secret",
    "authorization",
    "bearer",
    "api_key",
    "cookie",
    "credential",
    "digest",
    "csrf",
    "jwt",
    "otp",
    "session_id",
    "email",
    "username",
    "phone",
)

# Expressions the resolver cannot read, with the reason each is safe. The key is
# ``(module under api/, enclosing function, expression)``: no line number, so an edit above
# it does not break the entry. An entry that no longer matches anything fails the test, so
# the list cannot go stale.
ALLOWED_UNRESOLVED: dict[tuple[str, str, str], str] = {}

# Names that contain a forbidden substring but are safe, with the reason they are safe.
# An entry that nothing logs any more fails the test.
ALLOWED_KEYS = frozenset(
    {
        # Opaque per-request/session identifiers from the JWT, not credentials on their
        # own: holding a jti or sid does not let anyone mint or replay a token.
        "jti",
        "sid",
        # A keyed HMAC tag of an address (``api.auth.logging.hash_email``), set from that
        # call at every site: it correlates repeated attempts and reveals no address.
        "email_hash",
        # Integer counts of the model's tokens (text units) in one assistant turn, summed
        # from the usage the model server reports; never a credential.
        "input_tokens",
        "output_tokens",
        "total_tokens",
        # What Cloudflare's siteverify answered for a Turnstile token: the action name the
        # widget was rendered with and the hostname it ran on. Both are public page
        # identifiers; the token itself never reaches the record.
        "token_action",
        "token_hostname",
    }
)


class _Unresolved(NamedTuple):
    """An ``extra`` expression the resolver could not read.

    :param function: The function the expression sits in, ``Class.method`` for a method and
        ``<module>`` outside any function.
    :param expression: The source text of the expression.
    :param line: Its line.
    """

    function: str
    expression: str
    line: int


def _called_name(func: ast.expr) -> str:
    """Return the name a call goes to: a bare name, or the attribute of ``self.x``."""
    return func.id if isinstance(func, ast.Name) else getattr(func, "attr", "")


def _parameters(function: _Function) -> list[ast.arg]:
    """Return every parameter of a function, ``*args`` and ``**kwargs`` included."""
    arguments = function.args
    extra = (arguments.vararg, arguments.kwarg)
    return [
        *arguments.posonlyargs,
        *arguments.args,
        *arguments.kwonlyargs,
        *(arg for arg in extra if arg is not None),
    ]


def _binds(scope: _Scope, name: str) -> bool:
    """Tell whether a name is local to a scope: a parameter, or bound in the scope's own block.

    A ``global`` or ``nonlocal`` statement hands the name to an outer scope.
    """
    nodes = list(scope_nodes(scope.body))
    if any(isinstance(n, (ast.Global, ast.Nonlocal)) and name in n.names for n in nodes):
        return False
    if not isinstance(scope, ast.Module) and any(p.arg == name for p in _parameters(scope)):
        return True
    return any(
        (isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store) and n.id == name)
        or (isinstance(n, ast.ExceptHandler) and n.name == name)
        for n in nodes
    )


def _bound_value(use: ast.Name, parent: ast.AST) -> ast.expr | None:
    """Return the value a plain assignment binds a name to, None for any other binding."""
    if isinstance(parent, ast.Assign) and use in parent.targets:
        return parent.value
    if isinstance(parent, (ast.AnnAssign, ast.NamedExpr)) and parent.target is use:
        return parent.value
    return None


def _leaves_dict_alone(use: ast.Name, parent: ast.AST) -> bool:
    """Tell whether a use of a dict name leaves the dict as it is.

    A spread, an ``extra=`` value, a test, a comparison or a return does. Anything else could
    hand it to code that changes it: a call argument, another name, a container.
    """
    if isinstance(parent, ast.keyword):
        return parent.arg in {None, "extra"}
    if isinstance(parent, ast.Dict):
        pairs = zip(parent.keys, parent.values, strict=True)
        return any(key is None and value is use for key, value in pairs)
    return isinstance(parent, (ast.Return, ast.Compare, ast.UnaryOp, ast.If, ast.While, ast.Assert))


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

    def _scope(self, node: ast.AST) -> _Scope:
        """Return the function or module a node sits in, the node itself if it is one."""
        while not isinstance(node, (*_FUNCTIONS, ast.Module)):
            node = self.parents[node]
        return node

    def _chain(self, node: ast.AST) -> list[_Scope]:
        """Return the scopes a name at a node is looked up in, innermost first, class bodies out."""
        scopes = [self._scope(node)]
        while not isinstance(scopes[-1], ast.Module):
            scopes.append(self._scope(self.parents[scopes[-1]]))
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
            self._qualified_name(self._scope(anchor)), ast.unparse(expression), expression.lineno
        )
        if found not in self.unresolved:
            self.unresolved.append(found)

    def _function(self, name: str, anchor: ast.AST) -> _Function | None:
        """Find the function a bare name calls: a def in the functions around it, or the module."""
        for scope in self._chain(anchor):
            for statement in scope.body:
                if isinstance(statement, _FUNCTIONS) and statement.name == name:
                    return statement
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
                elif isinstance(key, ast.Constant) and isinstance(key.value, str):
                    self.keys.append((key.value, key.lineno))
                else:
                    self._unread(key, anchor)
        elif isinstance(expression, ast.Name):
            self._name(expression, anchor)
        elif (
            isinstance(expression, ast.Call)
            and (function := self._target(expression.func)) is not None
        ):
            self._returned(function)
        else:
            self._unread(expression, anchor)

    def _returned(self, function: _Function) -> None:
        """Collect the field names of the dicts a function returns."""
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
                self._fields(node.value, node)
        self._active.discard(guard)

    def _name(self, expression: ast.Name, anchor: ast.expr | ast.stmt) -> None:
        """Collect the field names of the dict a name holds.

        The name belongs to the nearest enclosing function that binds it, or to the module.
        Every binding and every store in that scope counts, wherever it sits, so a rebinding
        in a branch or after the log call cannot hide keys.
        """
        name = expression.id
        owner = next((s for s in self._chain(anchor) if _binds(s, name)), self.tree)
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
                if parameter is not owner.args.kwarg:
                    return False
                self._callers(owner, expression)
                found = True
        for use in ast.walk(owner):
            if not (isinstance(use, ast.Name) and use.id == name):
                continue
            parent = self.parents[use]
            if isinstance(use.ctx, ast.Store):
                value = _bound_value(use, parent)
                if isinstance(value, ast.Dict):
                    self._fields(value, value)
                else:
                    self._unread(expression, anchor)
                found = True
            elif isinstance(use.ctx, ast.Load):
                self._load(use, parent, expression, anchor)
        return found

    def _load(
        self, use: ast.Name, parent: ast.AST, expression: ast.Name, anchor: ast.expr | ast.stmt
    ) -> None:
        """Read one use of a dict name: a store adds a key, an unseen change is unresolved."""
        if isinstance(parent, ast.Subscript) and parent.value is use:
            if isinstance(parent.ctx, ast.Store):
                key = parent.slice
                if isinstance(key, ast.Constant) and isinstance(key.value, str):
                    self.keys.append((key.value, key.lineno))
                else:
                    self._unread(parent, anchor)
        elif isinstance(parent, ast.Attribute):
            if parent.attr in {"update", "setdefault"}:
                self._unread(expression, anchor)
        elif not _leaves_dict_alone(use, parent):
            self._unread(expression, anchor)

    def _callers(self, function: _Function, expression: ast.Name) -> None:
        """Collect the keyword names callers pass to the ``**kwargs`` of a private function.

        A public function can be called from another module, which this walk does not read, so
        its ``**kwargs`` stay unresolved. So do those of a private function that nothing in the
        module calls, that is used as a value, or that an attribute of its name reaches through
        a receiver the walk cannot match (a subclass, ``other.f``). A keyword that names a
        parameter of the function does not reach ``**kwargs``.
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
            if self._target(ref) is not function:
                if isinstance(ref, ast.Attribute):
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
    return [
        (key, lineno)
        for key, lineno in _extra_keys(path)
        if key not in ALLOWED_KEYS and any(part in key.lower() for part in FORBIDDEN_KEY_PARTS)
    ]


def _unallowed_unresolved(path: Path) -> list[_Unresolved]:
    """Find the unresolved ``extra`` expressions of one module that nothing allows."""
    module = path.relative_to(API_ROOT).as_posix()
    return [
        found
        for found in _unresolved_extras(path)
        if (module, found.function, found.expression) not in ALLOWED_UNRESOLVED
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
        "reason the fields are safe."
    )


def _stale_allowances() -> list[tuple[str, str, str]]:
    """Return the ALLOWED_UNRESOLVED entries that no longer match an unreadable ``extra``."""
    seen = {
        (module.relative_to(API_ROOT).as_posix(), found.function, found.expression)
        for module in _api_modules()
        for found in _unresolved_extras(module)
    }
    return sorted(set(ALLOWED_UNRESOLVED) - seen)


def test_every_allowed_unresolved_entry_is_still_needed():
    """
    GIVEN the ALLOWED_UNRESOLVED entries
    WHEN the modules they name are resolved again
    THEN each entry still matches an expression the resolver cannot read, so a fixed or moved
        expression leaves no stale allowance behind
    """
    # GIVEN/WHEN
    stale = _stale_allowances()

    # THEN
    assert stale == []
    assert all(reason.strip() for reason in ALLOWED_UNRESOLVED.values())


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
    monkeypatch.setitem(ALLOWED_UNRESOLVED, other, "names a different expression")

    # WHEN/THEN
    assert [found.expression for found in _unallowed_unresolved(module)] == ["fields"]
    assert _stale_allowances() == [other]
    monkeypatch.setitem(ALLOWED_UNRESOLVED, ("svc.py", "send", "fields"), "a reason")
    assert _unallowed_unresolved(module) == []
    assert _stale_allowances() == [other]


def test_the_guard_actually_catches_a_bad_key(tmp_path):
    """
    GIVEN a module that logs a raw password field
    WHEN its extra keys are collected
    THEN the forbidden substring check flags it

    Without this the parametrised test above would pass just as happily if
    ``_extra_keys`` silently returned nothing.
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
    assert any(part in key for key in keys for part in FORBIDDEN_KEY_PARTS)


@pytest.mark.parametrize("part", FORBIDDEN_KEY_PARTS)
def test_every_forbidden_key_part_is_flagged_in_any_case(tmp_path, part):
    """
    GIVEN a log call with a key made of one forbidden name part, in lower and in mixed case
    WHEN the guard collects the forbidden keys
    THEN both are flagged
    """
    # GIVEN
    keys = [part, part.title()]
    fields = ", ".join(f'"{key}": 1' for key in keys)
    module = _write(tmp_path, f'logger.info("m", extra={{"event": "x", {fields}}})\n')

    # WHEN
    found = [key for key, _ in _forbidden_keys(module)]

    # THEN
    assert found == keys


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
    assert any(part in key for part in FORBIDDEN_KEY_PARTS)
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
    ],
)
def test_a_call_or_keyword_is_matched_to_the_right_definition(tmp_path, source, keys):
    """
    GIVEN a module function and a method of the same name, or a keyword-only parameter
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
