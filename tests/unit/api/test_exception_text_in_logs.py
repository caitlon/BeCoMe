"""Static rule: a caught exception reaches a log call only in a few allowed forms.

The message of an exception can quote anything its raiser saw: a bucket host, an object key, a
database row, a user's text. A record, a Sentry context or a printed line that carries that
message leaks it. So in every module under ``api/`` an exception variable may appear inside a
call that writes text somewhere only as

* the whole value of ``exc_info=``, a keyword on a logger call, whatever the expression is:
  ``exc_info=e``, ``exc_info=(type(e), e, e.__traceback__)``, ``exc_info=None if e is None
  else (type(e), e, e.__traceback__)`` or ``exc_info=True``. The value goes to the formatters,
  which print an exception by its type and frames and never by its message, and to the
  ``before_send`` scrubbing. ``exc_info=`` on ``print``, ``warnings.warn`` or a Sentry call
  is not this form and is checked like any other argument;
* ``type(<expression>).__name__``, whatever the expression is, because only the name of a
  class comes out of it: ``type(first_exception(exc)).__name__`` is allowed;
* ``<expression>.__class__.__name__``, for the same reason;
* ``raised_at(<var>)`` from ``api/assistant/agent/generation.py``;
* ``<sanitizer>(<var>, ...)`` for a function listed in ``SANITIZERS``, with the exception
  variable itself as an argument. ``SANITIZERS`` is short and every entry says why the
  function never lets the text out; ``sanitizer(str(e))`` is still a violation, and a
  function that is not listed is flagged.

Anything else is a violation, wherever it sits in the call's arguments: a positional message
or %-argument, a keyword value, ``extra={...}``, ``stack_info``, inside an f-string, ``str(e)``,
``repr(e)``, ``e.args``, ``{**e.__dict__}`` or a dict value. The calls it covers are the logger
calls of ``api/``, ``print``, ``warnings.warn`` and these Sentry calls: ``capture_message``,
``set_context``, ``set_extra``, ``set_tag`` and ``add_breadcrumb``. ``capture_exception(e)``
is not covered, because the event it builds goes through ``before_send``.

What counts as an exception variable, and how far the rule follows it:

* the name of every ``except ... as name`` handler, inside that handler's body only;
* a plain alias inside that body, ``other = name``, and an alias of an alias, but not
  ``other = f(name)``, ``other = str(name)`` or a tuple unpack;
* every parameter of a function whose annotation names an exception type, inside that
  function: ``BaseException``, ``Exception`` or any name or attribute that ends in ``Error``
  or ``Exception``, alone, in ``X | None``, in ``Optional[X]`` or ``Union[X, Y]``, or as a
  quoted forward reference. A parameter with no annotation, or one that holds a collection or
  a callable of exceptions, is not followed; its aliases in the function body are;
* a name bound to a call of ``.exception()`` on something that is not a logger, such as
  ``failure = task.exception()`` or ``(failure := watcher.exception())``, because that is how
  ``asyncio`` hands over the exception of a task that has finished.

An exception that reaches a log call by another route (a loop over a list of exceptions, an
attribute such as ``self.error``, the result of a function) is out of reach of a syntax-tree
walk. The route into ``api/assistant/`` that matters most, a message built into the raised
exception itself, is covered by the literal-message rule in
``tests/unit/api/assistant/test_logger_calls.py``.

The reach tests at the end pin that the scan sees the real handlers of ``api/``, so the
parametrised test over every module cannot pass on an empty scan.
"""

import ast
from pathlib import Path
from typing import NamedTuple

import pytest

from tests.shared.ast_scopes import scope_nodes
from tests.unit.api.assistant.test_logger_calls import LOG_METHODS, _receiver_is_a_logger

API_ROOT = Path(__file__).resolve().parents[3] / "api"

# Calls of the Sentry SDK that write text into an event. ``capture_exception`` is left out on
# purpose: its event goes through ``before_send``, which scrubs the exception values.
SENTRY_SINKS = frozenset(
    {"capture_message", "set_context", "set_extra", "set_tag", "add_breadcrumb"}
)
EXCEPTION_SUFFIXES = ("Error", "Exception")

# Functions that take an exception and return something safe to log. A call with the exception
# variable as an argument is allowed. Each name must be defined in ``api/``: a test fails when
# an entry goes stale.
SANITIZERS: dict[str, str] = {
    # api/assistant/upstream.py
    "role_of": "reads the role tag on the exception or its class, never its text",
    # api/services/storage/railway_bucket_storage_service.py
    "_gateway_error_fields": "reads only the S3 error code and the HTTP status of the answer",
}


class ExceptionUse(NamedTuple):
    """One occurrence of an exception variable inside a call that writes text.

    :param line: Line of the occurrence.
    :param variable: The name of the exception variable.
    :param sink: The call that writes the text, as written in the source.
    :param allowed: True for one of the allowed forms.
    """

    line: int
    variable: str
    sink: str
    allowed: bool


def _is_exception_name(identifier: str) -> bool:
    """Say whether a name written in an annotation is an exception class by its spelling."""
    return identifier == "BaseException" or identifier.endswith(EXCEPTION_SUFFIXES)


def _is_exception_annotation(node: ast.expr) -> bool:
    """Say whether an annotation names an exception type.

    :param node: The annotation of a parameter.
    :return: True for an exception class, ``X | None``, ``Optional[X]``, ``Union[X, Y]`` and a
        quoted form of those. A subscript of anything else (``type[Exception]``,
        ``Callable[[Exception], None]``, ``list[Exception]``) is not an exception instance.
    """
    if isinstance(node, ast.Name):
        return _is_exception_name(node.id)
    if isinstance(node, ast.Attribute):
        return _is_exception_name(node.attr)
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr):
        return _is_exception_annotation(node.left) or _is_exception_annotation(node.right)
    if isinstance(node, ast.Subscript):
        base = node.value
        label = base.id if isinstance(base, ast.Name) else getattr(base, "attr", "")
        if label not in {"Optional", "Union"}:
            return False
        members = node.slice.elts if isinstance(node.slice, ast.Tuple) else [node.slice]
        return any(_is_exception_annotation(member) for member in members)
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        try:
            return _is_exception_annotation(ast.parse(node.value, mode="eval").body)
        except SyntaxError:
            return False
    return False


def _plain_bindings(nodes: list[ast.AST]) -> list[tuple[str, ast.expr]]:
    """List the ``name = value`` bindings among some nodes.

    :param nodes: The nodes of one scope.
    :return: ``(name, value)`` for each assignment, annotated assignment and walrus whose target
        is a single name. A tuple target is left out.
    """
    found: list[tuple[str, ast.expr]] = []
    for node in nodes:
        if isinstance(node, ast.Assign):
            targets, value = node.targets, node.value
        elif isinstance(node, (ast.AnnAssign, ast.NamedExpr)) and node.value is not None:
            targets, value = [node.target], node.value
        else:
            continue
        found.extend((target.id, value) for target in targets if isinstance(target, ast.Name))
    return found


def _with_aliases(statements: list[ast.stmt], names: frozenset[str]) -> frozenset[str]:
    """Add the plain aliases of some names, ``other = name``, to the names.

    :param statements: The block to read.
    :param names: The exception variables of the block.
    :return: The names and every name bound to one of them or to an alias of one of them.
    """
    bindings = [
        (target, value.id)
        for target, value in _plain_bindings(list(scope_nodes(statements)))
        if isinstance(value, ast.Name)
    ]
    known = set(names)
    grew = True
    while grew:
        grew = False
        for target, source in bindings:
            if source in known and target not in known:
                known.add(target)
                grew = True
    return frozenset(known)


def _exception_accessors(statements: list[ast.stmt]) -> frozenset[str]:
    """Find the names bound to the result of ``<something>.exception()``.

    :param statements: The body of a function.
    :return: The names. A logger's own ``.exception(...)`` call returns nothing and is left out.
    """
    return frozenset(
        name
        for name, value in _plain_bindings(list(scope_nodes(statements)))
        if isinstance(value, ast.Call)
        and isinstance(value.func, ast.Attribute)
        and value.func.attr == "exception"
        and not value.args
        and not _receiver_is_a_logger(value.func.value)
    )


class _UseFinder(ast.NodeVisitor):
    """Find the exception variables inside the arguments of one call that writes text."""

    def __init__(self, names: frozenset[str], sink: str) -> None:
        self._names = names
        self.sink = sink
        self.uses: list[ExceptionUse] = []

    def _record(self, node: ast.Name, *, allowed: bool) -> None:
        self.uses.append(ExceptionUse(node.lineno, node.id, self.sink, allowed))

    def _variable(self, node: ast.expr) -> ast.Name | None:
        if isinstance(node, ast.Name) and node.id in self._names:
            return node
        return None

    def record_inside(self, expression: ast.expr) -> None:
        """Record every exception variable inside an expression as an allowed use."""
        for part in ast.walk(expression):
            if isinstance(part, ast.Name) and part.id in self._names:
                self._record(part, allowed=True)

    def visit_Attribute(self, node: ast.Attribute) -> None:
        """Allow ``type(<expression>).__name__`` and ``<expression>.__class__.__name__``."""
        if node.attr == "__name__":
            inner = node.value
            if (
                isinstance(inner, ast.Call)
                and isinstance(inner.func, ast.Name)
                and inner.func.id == "type"
                and len(inner.args) == 1
                and not inner.keywords
            ):
                self.record_inside(inner.args[0])
                return
            if isinstance(inner, ast.Attribute) and inner.attr == "__class__":
                self.record_inside(inner.value)
                return
        self.generic_visit(node)

    def visit_Call(self, node: ast.Call) -> None:
        """Allow ``raised_at(var)`` and a listed sanitizer called with the variable itself."""
        func = node.func
        called = func.id if isinstance(func, ast.Name) else getattr(func, "attr", "")
        if (
            called == "raised_at"
            and len(node.args) == 1
            and not node.keywords
            and (name := self._variable(node.args[0])) is not None
        ):
            self._record(name, allowed=True)
            return
        if called in SANITIZERS:
            for argument in [*node.args, *(keyword.value for keyword in node.keywords)]:
                if (name := self._variable(argument)) is not None:
                    self._record(name, allowed=True)
                else:
                    self.visit(argument)
            return
        self.generic_visit(node)

    def visit_Name(self, node: ast.Name) -> None:
        """Report any other use of an exception variable."""
        if node.id in self._names and isinstance(node.ctx, ast.Load):
            self._record(node, allowed=False)


class _ExceptionUseScanner(ast.NodeVisitor):
    """Walk a module, track which names hold an exception, and inspect every text-writing call."""

    def __init__(self, tree: ast.Module) -> None:
        self._names: frozenset[str] = frozenset()
        self.uses: list[ExceptionUse] = []
        # Names imported straight from a module whose function writes text, mapped to the
        # kind of call they are: ``from sentry_sdk import capture_message``.
        self._imported: dict[str, str] = {}
        for node in ast.walk(tree):
            if not isinstance(node, ast.ImportFrom) or node.module is None:
                continue
            for alias in node.names:
                if node.module.split(".")[0] == "sentry_sdk" and alias.name in SENTRY_SINKS:
                    self._imported[alias.asname or alias.name] = "sentry"
                elif node.module == "warnings" and alias.name == "warn":
                    self._imported[alias.asname or alias.name] = "warnings"

    def _sink(self, node: ast.Call) -> str | None:
        """Say which kind of text-writing call this is, or None when it is another call."""
        func = node.func
        if isinstance(func, ast.Attribute):
            if func.attr in LOG_METHODS and _receiver_is_a_logger(func.value):
                return "log"
            if func.attr in SENTRY_SINKS:
                return "sentry"
            if (
                func.attr == "warn"
                and isinstance(func.value, ast.Name)
                and func.value.id == "warnings"
            ):
                return "warnings"
        elif isinstance(func, ast.Name):
            if func.id == "print":
                return "print"
            return self._imported.get(func.id)
        return None

    def _inspect(self, node: ast.Call, kind: str) -> None:
        finder = _UseFinder(self._names, ast.unparse(node.func))
        for argument in node.args:
            finder.visit(argument)
        for keyword in node.keywords:
            if kind == "log" and keyword.arg == "exc_info":
                finder.record_inside(keyword.value)
            else:
                finder.visit(keyword.value)
        self.uses.extend(finder.uses)

    def visit_Call(self, node: ast.Call) -> None:
        """Inspect the call when it writes text, then read the calls nested in it."""
        kind = self._sink(node)
        if kind is not None and self._names:
            self._inspect(node, kind)
        self.generic_visit(node)

    def visit_FunctionDef(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
        """Start a scope: the parameters annotated as exceptions are exception variables."""
        arguments = node.args
        every = [*arguments.posonlyargs, *arguments.args, *arguments.kwonlyargs]
        every.extend(arg for arg in (arguments.vararg, arguments.kwarg) if arg is not None)
        typed = {
            arg.arg
            for arg in every
            if arg.annotation is not None and _is_exception_annotation(arg.annotation)
        }
        scope = (self._names - {arg.arg for arg in every}) | typed
        scope |= _exception_accessors(node.body)
        outer, self._names = self._names, _with_aliases(node.body, frozenset(scope))
        for statement in node.body:
            self.visit(statement)
        self._names = outer

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        """Start a scope, as for a plain function."""
        self.visit_FunctionDef(node)

    def visit_Lambda(self, node: ast.Lambda) -> None:
        """Start a scope: the parameters of a lambda hide the names of the block around it."""
        arguments = node.args
        every = [*arguments.posonlyargs, *arguments.args, *arguments.kwonlyargs]
        every.extend(arg for arg in (arguments.vararg, arguments.kwarg) if arg is not None)
        outer = self._names
        self._names = outer - {arg.arg for arg in every}
        self.visit(node.body)
        self._names = outer

    def visit_ExceptHandler(self, node: ast.ExceptHandler) -> None:
        """Start a scope: the name of the handler is an exception variable in its body."""
        if node.type is not None:
            self.visit(node.type)
        outer = self._names
        if node.name is not None:
            self._names = _with_aliases(node.body, outer | {node.name})
        for statement in node.body:
            self.visit(statement)
        self._names = outer


def exception_uses(path: Path) -> list[ExceptionUse]:
    """Find every use of an exception variable inside a call that writes text.

    :param path: Module to scan.
    :return: The uses, allowed and not, in source order.
    """
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    scanner = _ExceptionUseScanner(tree)
    scanner.visit(tree)
    return sorted(scanner.uses, key=lambda use: (use.line, use.variable, use.sink))


def exception_text_violations(path: Path) -> list[ExceptionUse]:
    """Find the uses of an exception variable that are not one of the allowed forms.

    :param path: Module to scan.
    :return: The violations, in source order.
    """
    return [use for use in exception_uses(path) if not use.allowed]


def _api_modules() -> list[Path]:
    """Return every Python module under ``api/``."""
    return sorted(API_ROOT.rglob("*.py"))


def _module_id(path: Path) -> str:
    return path.relative_to(API_ROOT).as_posix()


@pytest.mark.parametrize("module", _api_modules(), ids=_module_id)
def test_no_exception_text_reaches_a_log_call_outside_the_allowed_forms(module):
    """
    GIVEN a module under api/
    WHEN every use of an exception variable inside a logger call, a print, a warnings.warn or
        a Sentry call that writes text is read
    THEN each is inside exc_info=, type(<var>).__name__, <var>.__class__.__name__,
        raised_at(<var>) or a listed sanitizer, so the message of an exception never reaches
        a record
    """
    # GIVEN/WHEN
    source = module.read_text(encoding="utf-8").splitlines()
    offenders = [
        f"line {use.line}: {use.variable} in {use.sink}(...): {source[use.line - 1].strip()}"
        for use in exception_text_violations(module)
    ]

    # THEN
    assert not offenders, (
        f"{_module_id(module)} writes the text of an exception: {offenders}. Pass "
        "exc_info=<var> or log type(<var>).__name__ or raised_at(<var>); the message of an "
        "exception can quote a host, a key or a user's text. See the rule in the docstring of "
        "tests/unit/api/test_exception_text_in_logs.py."
    )


_HEADER = (
    "import warnings\n"
    "import sentry_sdk\n"
    "from sentry_sdk import capture_message as report\n"
    "from warnings import warn\n"
    "\n"
    "\n"
    "def work(task):\n"
    "    try:\n"
    "        run()\n"
    "    except ValueError as e:\n"
)
_HEADER_LINES = _HEADER.count("\n")


def _in_handler(body: str) -> str:
    """Build a module whose ``except ValueError as e`` handler holds the given lines."""
    lines = "".join(f"        {line}\n" for line in body.splitlines())
    return _HEADER + lines


def _write(tmp_path: Path, source: str) -> Path:
    module = tmp_path / "planted.py"
    module.write_text(source, encoding="utf-8")
    return module


@pytest.mark.parametrize(
    "body",
    [
        'logger.warning("failed: %s", e)',
        'logger.warning("failed: %s", str(e))',
        'logger.warning("failed: %s", repr(e))',
        'logger.warning("failed: %s", e.args)',
        'logger.warning("failed: %s", type(e))',
        'logger.warning("failed: %s", describe(e))',
        'logger.warning("failed", extra={"detail": describe(e)})',
        'logger.warning("failed", extra={"role": role_of(str(e))})',
        'logger.warning("failed", extra={"role": role_of(e.args)})',
        'logger.warning("failed", extra={"role": role_of(describe(e))})',
        'logger.warning("failed: %s", str(type(e)))',
        'logger.warning("failed: %s", type(e).__name__, extra={"detail": str(e)})',
        'logger.error(f"x {e}")',
        'logger.error(f"x {e!r}")',
        'logger.error("x", extra={"error": str(e)})',
        'logger.error("x", extra={"detail": e})',
        'logger.error("x", extra={**e.__dict__})',
        'logger.error("x", extra={"outer": {"inner": str(e)}})',
        'logger.error("x", stack_info=str(e))',
        'print("x", exc_info=e)',
        'warnings.warn("x", exc_info=e)',
        'sentry_sdk.set_extra("k", exc_info=e)',
        'logger.error("x %s", e, exc_info=e)',
        'logger.error("x", extra={"detail": str(e)}, exc_info=e)',
        'logger.log(40, "x %s", e)',
        'logging.getLogger("x").error("x %s", e)',
        'err = e\nlogger.info("x %s", err)',
        'first = e\nsecond = first\nlogger.info("x %s", second)',
        "print(e)",
        "warnings.warn(str(e))",
        "warn(str(e))",
        "sentry_sdk.capture_message(str(e))",
        "report(str(e))",
        'sentry_sdk.set_context("c", {"e": str(e)})',
        'sentry_sdk.set_extra("k", e)',
        'sentry_sdk.set_tag("k", str(e))',
        "sentry_sdk.add_breadcrumb(message=str(e))",
        'sentry_sdk.get_current_scope().set_tag("k", str(e))',
    ],
)
def test_a_handler_that_writes_the_exception_text_is_found(tmp_path, body):
    """
    GIVEN an except handler that puts its exception into a log call, a print, a warning or a
        Sentry call in a form that is not allowed: bare, through str, repr, args or type, in
        an f-string, an extra value, a spread, stack_info or an alias
    WHEN the rule reads the module
    THEN it reports the last line of the handler body, the line that writes the text
    """
    # GIVEN
    module = _write(tmp_path, _in_handler(body))
    last_line = _HEADER_LINES + len(body.splitlines())

    # WHEN
    found = exception_text_violations(module)

    # THEN
    assert found
    assert {use.line for use in found} == {last_line}


@pytest.mark.parametrize(
    "annotation",
    [
        "ValueError",
        "BaseException",
        "Exception",
        "ValueError | None",
        "None | OSError",
        "Optional[OSError]",
        "typing.Optional[OSError]",
        "Union[OSError, KeyError]",
        "botocore.exceptions.ClientError",
        "exceptions.ClientError",
        '"RuntimeError"',
        '"ValueError | None"',
        "ValidationException",
    ],
)
def test_a_parameter_annotated_as_an_exception_is_followed(tmp_path, annotation):
    """
    GIVEN a helper whose parameter is annotated as an exception, in each form the rule reads,
        and which logs the parameter
    WHEN the rule reads the module
    THEN it reports the log call, though the helper has no except handler
    """
    # GIVEN
    module = _write(
        tmp_path,
        f"def _log_store_unavailable(op, exc: {annotation}):\n"
        '    logger.error("Store %s down: %s", op, exc)\n',
    )

    # WHEN
    found = exception_text_violations(module)

    # THEN
    assert [(use.line, use.variable) for use in found] == [(2, "exc")]


def test_a_keyword_only_and_a_star_parameter_annotated_as_an_exception_are_followed(tmp_path):
    """
    GIVEN a helper with a keyword-only exception parameter and a *args of exceptions
    WHEN the rule reads it
    THEN the keyword-only parameter is reported, and the *args one is too when it is
        annotated with an exception type
    """
    # GIVEN
    module = _write(
        tmp_path,
        "async def helper(*, cause: ValueError, **extra: OSError):\n"
        '    log.warning("x %s", cause)\n'
        '    log.warning("x", extra={"y": extra})\n',
    )

    # WHEN
    found = exception_text_violations(module)

    # THEN
    assert [(use.line, use.variable) for use in found] == [(2, "cause"), (3, "extra")]


def test_a_task_exception_taken_with_exception_call_is_followed(tmp_path):
    """
    GIVEN a function that takes the exception of a finished task with task.exception(), by an
        assignment and by a walrus, and logs it
    WHEN the rule reads the module
    THEN both logging calls are reported, and the class-name form is allowed
    """
    # GIVEN
    module = _write(
        tmp_path,
        "def watch(task, watcher):\n"
        "    failure = task.exception()\n"
        '    logger.warning("failed: %s", failure)\n'
        "    if (other := watcher.exception()) is not None:\n"
        '        logger.warning("failed: %s", other)\n'
        '        logger.warning("failed: %s", type(other).__name__)\n',
    )

    # WHEN
    found = exception_uses(module)

    # THEN
    assert [(use.line, use.variable, use.allowed) for use in found] == [
        (3, "failure", False),
        (5, "other", False),
        (6, "other", True),
    ]


_CLEAN_MODULE = """
import sentry_sdk
from sentry_sdk import capture_exception

from api.assistant.agent.generation import raised_at


def work(message: str, count: int, handler: Callable[[Exception], None], cls: type[Exception]):
    try:
        run()
    except ValueError as e:
        logger.warning("failed", exc_info=e)
        logger.warning(f"failed: {type(e).__name__}")
        logger.warning("failed: %s", e.__class__.__name__)
        logger.warning("failed", extra={"event": "x", "where": raised_at(e)})
        logger.warning("failed: %s", type(e).__name__, exc_info=e)
        logger.error("failed", exc_info=(type(e), e, e.__traceback__))
        logger.error("failed", exc_info=None if e is None else (type(e), e, e.__traceback__))
        logger.error("failed", exc_info=True)
        sentry_sdk.capture_exception(e)
        capture_exception(e)
        sentry_sdk.set_tag("error_class", type(e).__name__)
        print(raised_at(e))
        logger.warning("failed: %s", type(first_exception(e)).__name__)
        logger.warning("failed: %s", make(e).__class__.__name__)
        logger.warning("failed", extra={"role": role_of(e), "fields": _gateway_error_fields(e)})
        logger.warning("failed", extra={"role": role_of(e, default="x")})
        logger.exception("failed")
    logger.info("%s %s", message, count)
    logger.info("%s %s", handler, cls)
    print(message)


def helper(exc: ValueError | None, other):
    logger.error("Store down", exc_info=exc)
    logger.error("Store down: %s", type(exc).__name__)
    logger.error("Store down: %s", other)


def untyped(exc):
    logger.error("Store down: %s", exc)
"""


def test_a_clean_module_passes(tmp_path):
    """
    GIVEN a module that uses exc_info=e, exc_info as a tuple of the type, the exception and
        its traceback, as a conditional expression and as True, type(e).__name__ in an f-string and as an argument,
        e.__class__.__name__, the class name of an expression built from e, raised_at(e) in
        extra, a listed sanitizer called with e, capture_exception(e) and a parameter
        annotated with a callable or a class of exceptions, and that logs an unannotated
        parameter
    WHEN the rule reads it
    THEN it finds no violation, and it did inspect the allowed uses
    """
    # GIVEN
    module = _write(tmp_path, _CLEAN_MODULE)

    # WHEN
    uses = exception_uses(module)

    # THEN
    assert exception_text_violations(module) == []
    assert len(uses) == 22
    assert {use.variable for use in uses} == {"e", "exc"}


def test_a_name_leaves_its_scope_with_the_handler_or_the_function(tmp_path):
    """
    GIVEN a handler named e, a later line in the same function that logs a plain variable named
        e, and a second function with an unannotated parameter named e
    WHEN the rule reads the module
    THEN only the use inside the handler is inspected
    """
    # GIVEN
    module = _write(
        tmp_path,
        "def work(e):\n"
        "    try:\n"
        "        run()\n"
        "    except ValueError as e:\n"
        '        logger.warning("x", exc_info=e)\n'
        '    logger.info("%s", e)\n'
        "\n"
        "\n"
        "def other(e):\n"
        '    logger.info("%s", e)\n',
    )

    # WHEN
    uses = exception_uses(module)

    # THEN
    assert [(use.line, use.allowed) for use in uses] == [(5, True)]


def test_the_scan_reaches_the_real_handlers_of_api():
    """
    GIVEN the modules under api/
    WHEN the uses of exception variables are counted
    THEN the type(failure).__name__ argument of the assistant route and the exc_info=exc calls
        of the storage service are among them, and the count across api/ is above 40, so the
        parametrised test above cannot pass on an empty scan
    """
    # GIVEN/WHEN
    total = sum(len(exception_uses(module)) for module in _api_modules())
    route = exception_uses(API_ROOT / "routes" / "assistant.py")
    storage = exception_uses(
        API_ROOT / "services" / "storage" / "railway_bucket_storage_service.py"
    )

    # THEN
    assert total > 40
    assert any(use.variable == "failure" and use.allowed for use in route)
    exc_info_uses = [use for use in storage if use.variable == "exc" and use.allowed]
    assert len(exc_info_uses) >= 3


def test_a_sanitizer_is_allowed_only_with_the_variable_itself_and_only_when_listed(tmp_path):
    """
    GIVEN a handler that logs role_of(e) and role_of(e, default=...), which are listed, and
        describe(e), which is not
    WHEN the rule reads the module
    THEN only the use in describe(e) is reported
    """
    # GIVEN
    module = _write(
        tmp_path,
        _in_handler(
            'logger.warning("a", extra={"role": role_of(e)})\n'
            'logger.warning("b", extra={"role": role_of(e, default="x")})\n'
            'logger.warning("c", extra={"role": describe(e)})'
        ),
    )

    # WHEN
    uses = exception_uses(module)

    # THEN
    first = _HEADER_LINES + 1
    assert [(use.line, use.allowed) for use in uses] == [
        (first, True),
        (first + 1, True),
        (first + 2, False),
    ]


def test_the_class_name_of_any_expression_is_allowed(tmp_path):
    """
    GIVEN a handler that logs type(first_exception(e)).__name__ and make(e).__class__.__name__
        but also type(first_exception(e)) without the name
    WHEN the rule reads the module
    THEN the two class-name forms are allowed, and the one that logs the class object is not
    """
    # GIVEN
    module = _write(
        tmp_path,
        _in_handler(
            'logger.warning("a", extra={"t": type(first_exception(e)).__name__})\n'
            'logger.warning("b", extra={"t": make(e).__class__.__name__})\n'
            'logger.warning("c", extra={"t": type(first_exception(e))})'
        ),
    )

    # WHEN
    uses = exception_uses(module)

    # THEN
    first = _HEADER_LINES + 1
    assert [(use.line, use.allowed) for use in uses] == [
        (first, True),
        (first + 1, True),
        (first + 2, False),
    ]


def test_every_sanitizer_is_still_defined_in_api():
    """
    GIVEN the SANITIZERS mapping
    WHEN the functions defined anywhere under api/ are collected
    THEN every sanitizer name is one of them and carries a reason, so a renamed or removed
        function does not leave a trusted name behind
    """
    # GIVEN/WHEN
    defined = {
        node.name
        for module in _api_modules()
        for node in ast.walk(ast.parse(module.read_text(encoding="utf-8")))
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
    }

    # THEN
    assert set(SANITIZERS) <= defined
    assert all(reason.strip() for reason in SANITIZERS.values())
