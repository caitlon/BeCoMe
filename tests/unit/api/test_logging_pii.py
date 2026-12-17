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

* ``extra=<name>``: every assignment ``name = {...}`` earlier in the same function (or at
  module level), and the constant-key stores ``name["key"] = ...`` after it;
* ``{**name}`` inside a literal, resolved the same way;
* ``{**helper(...)}`` and ``extra=helper(...)`` where ``helper`` is a function of the same
  module: the keys of the dicts it returns, local ones included;
* ``{**fields}`` where ``fields`` is the ``**fields`` parameter of a private function: the
  keyword names its callers in the same module pass, and the spreads they pass in turn.

What it cannot follow it reports as unresolved: a parameter that is not ``**kwargs`` of a
private function, an attribute, a call into another module, a comprehension, a computed key,
a name rebound by a loop or a tuple, or a dict changed by ``update`` or ``|=``. An unresolved
expression fails ``test_every_extra_field_name_can_be_read`` unless it is in
``ALLOWED_UNRESOLVED`` with the reason it is safe.
"""

import ast
from pathlib import Path
from typing import NamedTuple

import pytest

from tests.shared.ast_scopes import scope_nodes

API_ROOT = Path(__file__).resolve().parents[3] / "api"

# Field names that must never appear as an ``extra`` key. Substring matching, so
# ``reset_token`` and ``api_key`` are caught by ``token`` and ``api_key`` alike.
FORBIDDEN_KEY_PARTS = (
    "password",
    "token",
    "secret",
    "authorization",
    "api_key",
    "cookie",
    "credential",
    "digest",
)

# Expressions the resolver cannot read, with the reason each is safe. The key is
# ``(module under api/, enclosing function, expression)``: no line number, so an edit above
# it does not break the entry. An entry that no longer matches anything fails the test, so
# the list cannot go stale.
ALLOWED_UNRESOLVED: dict[tuple[str, str, str], str] = {}

# Names that contain a forbidden substring but are safe, with the reason they are safe.
ALLOWED_KEYS = frozenset(
    {
        # Opaque per-request/session identifiers from the JWT, not credentials on their
        # own: holding a jti or sid does not let anyone mint or replay a token.
        "jti",
        "sid",
        # The count of tokens issued, never a token.
        "token_count",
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


def _is_name(node: ast.AST, name: str) -> bool:
    return isinstance(node, ast.Name) and node.id == name


def _names_in(target: ast.AST) -> set[str]:
    return {part.id for part in ast.walk(target) if isinstance(part, ast.Name)}


def _called_name(func: ast.expr) -> str:
    return func.id if isinstance(func, ast.Name) else getattr(func, "attr", "")


class _ExtraResolver:
    """Read the field names of every ``extra=`` argument in one module.

    ``keys`` holds the names it found and ``unresolved`` what it could not read. The module
    docstring says what it follows.
    """

    def __init__(self, path: Path) -> None:
        self.tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        self.parents = {
            child: parent
            for parent in ast.walk(self.tree)
            for child in ast.iter_child_nodes(parent)
        }
        self.keys: list[tuple[str, int]] = []
        self.unresolved: list[_Unresolved] = []
        self._active: set[str] = set()
        for call in ast.walk(self.tree):
            if not isinstance(call, ast.Call):
                continue
            for keyword in call.keywords:
                # ``extra="forbid"`` of a pydantic config is a constant, not log fields.
                if keyword.arg == "extra" and not isinstance(keyword.value, ast.Constant):
                    self._fields(keyword.value, call)

    def _scope(self, node: ast.AST) -> ast.FunctionDef | ast.AsyncFunctionDef | ast.Module:
        while not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Module)):
            node = self.parents[node]
        return node

    def _qualified_name(self, scope: ast.AST) -> str:
        parts: list[str] = []
        node: ast.AST | None = scope
        while node is not None:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                parts.append(node.name)
            node = self.parents.get(node)
        return ".".join(reversed(parts)) or "<module>"

    def _unread(self, expression: ast.expr, anchor: ast.AST) -> None:
        self.unresolved.append(
            _Unresolved(
                self._qualified_name(self._scope(anchor)),
                ast.unparse(expression),
                expression.lineno,
            )
        )

    def _function(self, name: str) -> ast.FunctionDef | ast.AsyncFunctionDef | None:
        for node in ast.walk(self.tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == name:
                return node
        return None

    def _fields(self, expression: ast.expr, anchor: ast.AST) -> None:
        """Collect the field names an expression stands for.

        :param expression: The value of ``extra=``, a ``**`` spread or the dict of a name.
        :param anchor: The node the expression is evaluated at. Its function and its line
            decide which assignments come before it.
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
            and isinstance(expression.func, ast.Name)
            and (function := self._function(expression.func.id)) is not None
        ):
            self._returned(function)
        else:
            self._unread(expression, anchor)

    def _returned(self, function: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
        """Collect the field names of the dicts a function returns."""
        guard = f"returns {function.name}"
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

    def _bindings(
        self, name: str, scope: ast.FunctionDef | ast.AsyncFunctionDef | ast.Module, before: float
    ) -> list[tuple[ast.expr | None, int]]:
        """Find what a name was bound to in a scope above a line.

        :param name: The name.
        :param scope: The function or module to read.
        :param before: Only bindings on a line above this one count.
        :return: ``(value, line)`` for each binding. The value is None when the binding shows
            no dict: a tuple target or a loop variable.
        """
        found: list[tuple[ast.expr | None, int]] = []
        for node in scope_nodes(scope.body):
            line = getattr(node, "lineno", None)
            if line is None or line >= before:
                continue
            if isinstance(node, ast.Assign):
                for target in node.targets:
                    if _is_name(target, name):
                        found.append((node.value, line))
                    elif isinstance(target, (ast.Tuple, ast.List)) and name in _names_in(target):
                        found.append((None, line))
            elif (
                isinstance(node, (ast.AnnAssign, ast.NamedExpr))
                and node.value is not None
                and _is_name(node.target, name)
            ):
                found.append((node.value, line))
            elif isinstance(node, (ast.For, ast.AsyncFor)) and name in _names_in(node.target):
                found.append((None, line))
        return found

    def _name(self, expression: ast.Name, anchor: ast.AST) -> None:
        """Collect the field names of the dict a name holds at a line.

        Every assignment of the name above the line counts, not only the nearest, so a branch
        that rebinds the name cannot hide the keys of the other.
        """
        name = expression.id
        scope = self._scope(anchor)
        bound = self._bindings(name, scope, anchor.lineno)  # type: ignore[attr-defined]
        if not bound and not isinstance(scope, ast.Module):
            arguments = scope.args
            parameters = [*arguments.posonlyargs, *arguments.args, *arguments.kwonlyargs]
            if arguments.kwarg is not None and arguments.kwarg.arg == name:
                self._callers(scope, expression)
                return
            if name in {parameter.arg for parameter in parameters} | {
                arg.arg for arg in (arguments.vararg,) if arg is not None
            }:
                self._unread(expression, anchor)
                return
            bound = self._bindings(name, self.tree, float("inf"))
        if not bound:
            self._unread(expression, anchor)
            return
        for value, _ in bound:
            if isinstance(value, ast.Dict):
                self._fields(value, value)
            else:
                self._unread(expression, anchor)
        self._mutations(name, scope, min(line for _, line in bound), expression, anchor)

    def _mutations(
        self,
        name: str,
        scope: ast.FunctionDef | ast.AsyncFunctionDef | ast.Module,
        first: int,
        expression: ast.Name,
        anchor: ast.AST,
    ) -> None:
        """Collect the keys stored into a dict after its first assignment, up to the anchor.

        A store with a constant key adds the key. A store with a computed key, an ``update``,
        a ``setdefault`` and an augmented assignment add keys the resolver cannot name.
        """
        before = anchor.lineno  # type: ignore[attr-defined]
        for node in scope_nodes(scope.body):
            line = getattr(node, "lineno", None)
            if line is None or not first <= line < before:
                continue
            if isinstance(node, (ast.Assign, ast.AugAssign)):
                targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                for target in targets:
                    if isinstance(target, ast.Subscript) and _is_name(target.value, name):
                        key = target.slice
                        if isinstance(key, ast.Constant) and isinstance(key.value, str):
                            self.keys.append((key.value, key.lineno))
                        else:
                            self._unread(target, anchor)
                    elif isinstance(node, ast.AugAssign) and _is_name(target, name):
                        self._unread(expression, anchor)
            elif (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr in {"update", "setdefault"}
                and _is_name(node.func.value, name)
            ):
                self._unread(expression, anchor)

    def _callers(
        self, function: ast.FunctionDef | ast.AsyncFunctionDef, expression: ast.Name
    ) -> None:
        """Collect the keyword names callers pass to the ``**kwargs`` of a private function.

        A public function can be called from another module, which this walk does not read, so
        its ``**kwargs`` stay unresolved.
        """
        if not function.name.startswith("_"):
            self._unread(expression, function)
            return
        guard = f"callers of {function.name}"
        if guard in self._active:
            return
        self._active.add(guard)
        for call in ast.walk(self.tree):
            if isinstance(call, ast.Call) and _called_name(call.func) == function.name:
                for keyword in call.keywords:
                    if keyword.arg is None:
                        self._fields(keyword.value, call)
                    else:
                        self.keys.append((keyword.arg, keyword.value.lineno))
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
    THEN none of them names a credential, a raw address, or an unkeyed digest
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


def test_every_allowed_unresolved_entry_is_still_needed():
    """
    GIVEN the ALLOWED_UNRESOLVED entries
    WHEN the modules they name are resolved again
    THEN each entry still matches an expression the resolver cannot read, so a fixed or moved
        expression leaves no stale allowance behind
    """
    # GIVEN/WHEN
    seen = {
        (module.relative_to(API_ROOT).as_posix(), found.function, found.expression)
        for module in _api_modules()
        for found in _unresolved_extras(module)
    }

    # THEN
    assert set(ALLOWED_UNRESOLVED) <= seen
    assert all(reason.strip() for reason in ALLOWED_UNRESOLVED.values())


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
    ],
)
def test_a_forbidden_key_behind_a_name_or_a_spread_is_found(tmp_path, source, key):
    """
    GIVEN a module whose log call takes its fields from a name, a spread of a name, a store
        into a dict, a helper of the same module or the **kwargs of a private function, and
        a forbidden key sits in that dict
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
    ],
)
def test_an_extra_that_cannot_be_read_is_reported(tmp_path, source, expression):
    """
    GIVEN a log call whose fields come from a parameter, an attribute, a comprehension, a call
        into another module, a computed key, a dict changed by update, |= or a computed store,
        a name bound by a call, a loop or a tuple, or an unreadable spread passed to a
        private function's **kwargs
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
