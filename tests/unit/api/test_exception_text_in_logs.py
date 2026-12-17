"""Static rule: a caught exception reaches a log call only in a few allowed forms.

The message of an exception can quote anything its raiser saw: a bucket host, an object key, a
database row, a user's text. A record, a Sentry context or a printed line that carries that
message puts it into a log or a tracker. So in every module under ``api/`` an exception
variable may appear inside a call that writes text somewhere only as

* the whole value of ``exc_info=``, a keyword on a logger call, whatever the expression is:
  ``exc_info=e``, ``exc_info=(type(e), e, e.__traceback__)``, ``exc_info=None if e is None
  else (type(e), e, e.__traceback__)`` or ``exc_info=True``. The value goes to the formatters,
  which print a logged exception by its type and frames and never by its message, and to the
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
calls of ``api/``, ``print``, ``warnings.warn`` (also as ``import warnings as w`` or ``from
warnings import warn``) and these Sentry calls: ``capture_message``, ``capture_event``,
``set_context``, ``set_extra``, ``set_tag``, ``set_tags``, ``set_user`` and ``add_breadcrumb``.
``capture_exception(e)`` is not covered, because the event it builds goes through
``before_send``.

Some calls turn the exception being handled into text with no variable to see, so they are
flagged wherever they stand in ``api/``, under any alias of the module: the ``traceback``
functions ``format_exc``, ``print_exc``, ``format_exception``, ``format_exception_only``,
``print_exception`` and ``print_last``, a ``TracebackException`` built by its constructor or
by ``from_exception``, ``sys.exc_info()``, ``sys.exception()`` and the attributes
``sys.last_value`` and ``sys.last_exc``. ``traceback.format_tb`` is not among them: it prints
frames, not the message.

What counts as an exception variable, and how far the rule follows it:

* the name of every ``except ... as name`` handler, inside that handler's body only;
* the name in ``isinstance(<name>, <exception class>)``, inside the body of that ``if``, also
  when the call is one side of an ``and``; the class is ``BaseException``, ``Exception`` or a
  name or attribute that ends in ``Error`` or ``Exception``, alone or in a tuple;
* a plain alias inside those bodies, ``other = name``, and an alias of an alias, but not
  ``other = f(name)``, ``other = str(name)`` or a tuple unpack;
* every parameter of a function whose annotation names an exception type, inside that
  function: ``BaseException``, ``ExceptionGroup``, ``BaseExceptionGroup``, ``Exception`` or any
  name or attribute that ends in ``Error`` or ``Exception``, alone, in ``X | None``, in
  ``Optional[X]``, ``Union[X, Y]`` or ``Annotated[X, ...]``, or as a quoted forward reference.
  A parameter with no annotation, or one that holds a collection or a callable of exceptions,
  is not followed; its aliases in the function body are;
* a name bound to a call of ``.exception()`` on something that is not a logger, such as
  ``failure = task.exception()`` or ``(failure := watcher.exception())``, because that is how
  ``asyncio`` hands over the exception of a task that has finished.

What the rule does not see: a value derived from an exception (``msg = str(e)`` and then
``logger.info(msg)``), an exception held in a container (a list, a dict, a tuple unpacked
from a result), in an attribute (``self.last = e``) or returned by a function, an
unannotated parameter of a helper, ``isinstance`` in a conditional expression, a comprehension
or after an early exit, and a logger whose name does not end in ``logger`` or ``log``.

Text put into the message of a new exception, ``raise Error(f"... {value}")``, is outside this
rule, and ``tests/unit/api/assistant/test_logger_calls.py`` does not cover it either: its
literal-message rule reads logger calls only. The formatters print a logged exception by its
type and frames, never by its message.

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
    {
        "capture_message",
        "capture_event",
        "set_context",
        "set_extra",
        "set_tag",
        "set_tags",
        "set_user",
        "add_breadcrumb",
    }
)
EXCEPTION_SUFFIXES = ("Error", "Exception")
EXCEPTION_NAMES = frozenset({"BaseException", "BaseExceptionGroup", "ExceptionGroup"})
# Calls that turn the exception being handled, or the last one the interpreter kept, into text.
# They are flagged wherever they stand, because no argument names the exception they read.
TEXT_FROM_THE_CURRENT_EXCEPTION = {
    "traceback": frozenset(
        {
            "format_exc",
            "print_exc",
            "format_exception",
            "format_exception_only",
            "print_exception",
            "print_last",
        }
    ),
    "sys": frozenset({"exc_info", "exception"}),
}
# Attributes of ``sys`` that hold the last exception an interactive session did not handle.
LAST_EXCEPTION_ATTRIBUTES = frozenset({"last_value", "last_exc"})
WATCHED_MODULES = frozenset({"traceback", "sys", "warnings"})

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
    :param variable: The name of the exception variable, or for a call that reads the current
        exception (``traceback.format_exc``) the call as written.
    :param sink: The call that writes the text, as written in the source; empty for a call that
        reads the current exception.
    :param allowed: True for one of the allowed forms.
    """

    line: int
    variable: str
    sink: str
    allowed: bool


def _is_exception_name(identifier: str) -> bool:
    """Say whether a name written in an annotation is an exception class by its spelling."""
    return identifier in EXCEPTION_NAMES or identifier.endswith(EXCEPTION_SUFFIXES)


def _is_exception_annotation(node: ast.expr) -> bool:
    """Say whether an annotation names an exception type.

    :param node: The annotation of a parameter.
    :return: True for an exception class, ``ExceptionGroup[X]``, ``X | None``, ``Optional[X]``,
        ``Union[X, Y]``, ``Annotated[X, ...]`` and a quoted form of those. A subscript of
        anything else (``type[Exception]``, ``Callable[[Exception], None]``,
        ``list[Exception]``) is not an exception instance.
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
        if label in EXCEPTION_NAMES:
            return True
        members = node.slice.elts if isinstance(node.slice, ast.Tuple) else [node.slice]
        if label == "Annotated":
            return _is_exception_annotation(members[0])
        if label in {"Optional", "Union"}:
            return any(_is_exception_annotation(member) for member in members)
        return False
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        try:
            return _is_exception_annotation(ast.parse(node.value, mode="eval").body)
        except SyntaxError:
            return False
    return False


def _is_exception_class(node: ast.expr) -> bool:
    """Say whether the second argument of ``isinstance`` names an exception class.

    :param node: The class, or the tuple of classes.
    :return: True when the class, or any class of the tuple, is an exception by its spelling.
    """
    if isinstance(node, ast.Tuple):
        return any(_is_exception_class(member) for member in node.elts)
    return _is_exception_annotation(node)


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


def _narrowed_by(test: ast.expr) -> frozenset[str]:
    """Find the names that an ``if`` test proves to be exceptions when it is true.

    :param test: The test of an ``if``.
    :return: The name in ``isinstance(<name>, <exception class>)``, also when the call is one
        side of an ``and``.
    """
    if isinstance(test, ast.BoolOp) and isinstance(test.op, ast.And):
        return frozenset().union(*(_narrowed_by(value) for value in test.values))
    if (
        isinstance(test, ast.Call)
        and isinstance(test.func, ast.Name)
        and test.func.id == "isinstance"
        and len(test.args) == 2
        and isinstance(test.args[0], ast.Name)
        and _is_exception_class(test.args[1])
    ):
        return frozenset({test.args[0].id})
    return frozenset()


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
        # The local names of ``traceback``, ``sys`` and ``warnings``: ``import traceback as tb``.
        self._modules: dict[str, str] = {}
        # Names imported from those modules: ``from traceback import format_exc``.
        self._from_imports: dict[str, tuple[str, str]] = {}
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name in WATCHED_MODULES:
                        self._modules[alias.asname or alias.name] = alias.name
            elif isinstance(node, ast.ImportFrom) and node.module is not None:
                self._read_import_from(node)

    def _read_import_from(self, node: ast.ImportFrom) -> None:
        """Remember the names a ``from <module> import ...`` brings in that the rule watches."""
        for alias in node.names:
            local = alias.asname or alias.name
            if node.module is not None and node.module.split(".")[0] == "sentry_sdk":
                if alias.name in SENTRY_SINKS:
                    self._imported[local] = "sentry"
            elif node.module == "warnings" and alias.name == "warn":
                self._imported[local] = "warnings"
            if node.module in WATCHED_MODULES:
                self._from_imports[local] = (str(node.module), alias.name)

    def _resolve(self, expression: ast.expr) -> tuple[str, str] | None:
        """Say which function or attribute of a watched module an expression is.

        :param expression: A call's ``func``, or an attribute.
        :return: ``(module, name)``, through ``import m as alias`` and ``from m import name as
            alias``, or None.
        """
        if isinstance(expression, ast.Attribute) and isinstance(expression.value, ast.Name):
            module = self._modules.get(expression.value.id)
            return None if module is None else (module, expression.attr)
        if isinstance(expression, ast.Name):
            return self._from_imports.get(expression.id)
        return None

    def _reads_the_current_exception(self, node: ast.Call) -> bool:
        """Say whether a call turns the exception being handled into text.

        :param node: A call.
        :return: True for ``traceback.format_exc()`` and the other functions of
            ``TEXT_FROM_THE_CURRENT_EXCEPTION``, and for a ``TracebackException`` built by its
            constructor or by ``from_exception``, whose ``format`` prints the message.
        """
        resolved = self._resolve(node.func)
        if resolved is not None and resolved[1] in TEXT_FROM_THE_CURRENT_EXCEPTION.get(
            resolved[0], frozenset()
        ):
            return True
        func = node.func
        target = (
            func.value
            if isinstance(func, ast.Attribute) and func.attr == "from_exception"
            else func
        )
        return self._resolve(target) == ("traceback", "TracebackException")

    def _sink(self, node: ast.Call) -> str | None:
        """Say which kind of text-writing call this is, or None when it is another call."""
        func = node.func
        if isinstance(func, ast.Attribute):
            if func.attr in LOG_METHODS and _receiver_is_a_logger(func.value):
                return "log"
            if func.attr in SENTRY_SINKS:
                return "sentry"
            if self._resolve(func) == ("warnings", "warn"):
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
        """Flag a call that reads the current exception, inspect one that writes text, then
        read the calls nested in it."""
        if self._reads_the_current_exception(node):
            self.uses.append(ExceptionUse(node.lineno, ast.unparse(node.func), "", allowed=False))
        kind = self._sink(node)
        if kind is not None and self._names:
            self._inspect(node, kind)
        self.generic_visit(node)

    def visit_Attribute(self, node: ast.Attribute) -> None:
        """Flag ``sys.last_value`` and ``sys.last_exc``, which hold an exception nobody handled."""
        resolved = self._resolve(node)
        if resolved is not None and resolved[0] == "sys" and node.attr in LAST_EXCEPTION_ATTRIBUTES:
            self.uses.append(ExceptionUse(node.lineno, ast.unparse(node), "", allowed=False))
        self.generic_visit(node)

    def visit_If(self, node: ast.If) -> None:
        """Start a scope for the body of ``if isinstance(<name>, <exception class>)``."""
        self.visit(node.test)
        outer = self._names
        narrowed = _narrowed_by(node.test)
        if narrowed:
            self._names = _with_aliases(node.body, outer | narrowed)
        for statement in node.body:
            self.visit(statement)
        self._names = outer
        for statement in node.orelse:
            self.visit(statement)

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


def _describe(use: ExceptionUse) -> str:
    """Say in a few words what a violation is, for the failure message."""
    if use.sink:
        return f"{use.variable} in {use.sink}(...)"
    return f"{use.variable} reads the current exception"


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
        f"line {use.line}: {_describe(use)}: {source[use.line - 1].strip()}"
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
    "import sys\n"
    "import traceback\n"
    "import traceback as tb\n"
    "import warnings\n"
    "import warnings as w\n"
    "import sentry_sdk\n"
    "from sentry_sdk import capture_message as report\n"
    "from sys import exc_info\n"
    "from traceback import TracebackException, format_exc\n"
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
        "w.warn(str(e))",
        'sentry_sdk.set_tags({"k": str(e)})',
        'sentry_sdk.set_user({"id": str(e)})',
        'sentry_sdk.capture_event({"message": str(e)})',
        'scope.set_context("c", {"e": str(e)})',
        'scope.set_extra("k", str(e))',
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
        "ExceptionGroup",
        "BaseExceptionGroup",
        "ExceptionGroup[OSError]",
        'Annotated[OSError, "why"]',
        'typing.Annotated[Exception, "why"]',
        'Annotated[OSError, "why"] | None',
        'Optional[Annotated[OSError, "why"]]',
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


@pytest.mark.parametrize(
    "body",
    [
        'logger.error("x %s", traceback.format_exc())',
        "traceback.print_exc()",
        "text = traceback.format_exception(e)",
        "text = traceback.format_exception_only(e)",
        "traceback.print_exception(e)",
        "traceback.print_last()",
        'logger.error("x", extra={"trace": tb.format_exc()})',
        'logger.error("x %s", format_exc())',
        'text = "".join(TracebackException(type(e), e, None).format())',
        "text = TracebackException.from_exception(e).format_exception_only()",
        "text = tb.TracebackException(type(e), e, None).format()",
        'logger.error("x %s", exc_info())',
        'logger.error("x %s", sys.exc_info())',
        'logger.error("x %s", sys.exception())',
        'logger.error("x %s", sys.last_value)',
        'logger.error("x %s", sys.last_exc)',
        "print(traceback.format_exc())",
    ],
)
def test_a_call_that_reads_the_current_exception_is_found(tmp_path, body):
    """
    GIVEN a handler that turns the exception being handled into text with a traceback function
        or sys.exc_info(), under the module's name, an alias of it or a name imported from it
    WHEN the rule reads the module
    THEN it reports the line, though no exception variable appears in the call
    """
    # GIVEN
    module = _write(tmp_path, _in_handler(body))

    # WHEN
    found = exception_text_violations(module)

    # THEN
    assert [use.line for use in found] == [_HEADER_LINES + len(body.splitlines())]
    assert all(use.sink == "" for use in found)


def test_a_call_that_reads_the_current_exception_is_found_outside_a_handler(tmp_path):
    """
    GIVEN a helper with no handler and no exception parameter that returns traceback.format_exc()
        and a module-level read of sys.last_value, next to traceback.format_tb, which prints
        frames and not the message
    WHEN the rule reads the module
    THEN the two reads are reported and format_tb is not
    """
    # GIVEN
    module = _write(
        tmp_path,
        "import sys\n"
        "import traceback\n"
        "\n"
        "\n"
        "def helper(tb_object):\n"
        "    frames = traceback.format_tb(tb_object)\n"
        "    return traceback.format_exc(), frames\n"
        "\n"
        "\n"
        "LAST = sys.last_value\n",
    )

    # WHEN
    found = exception_text_violations(module)

    # THEN
    assert [(use.line, use.variable) for use in found] == [
        (7, "traceback.format_exc"),
        (10, "sys.last_value"),
    ]


def test_a_name_is_an_exception_inside_the_body_of_an_isinstance_test(tmp_path):
    """
    GIVEN a loop over the results of gather(..., return_exceptions=True) that logs each outcome
        inside if isinstance(outcome, Exception), in a tuple test joined by and, in an alias
        taken inside the body, and in the branches and after the ifs where it is not narrowed
    WHEN the rule reads the module
    THEN only the uses inside the narrowed bodies are inspected, and only the bare ones are
        violations
    """
    # GIVEN
    module = _write(
        tmp_path,
        "def work(results, item):\n"
        "    for outcome in results:\n"
        "        if isinstance(outcome, Exception):\n"
        '            logger.error("a %s", outcome)\n'
        '            logger.error("b %s", type(outcome).__name__)\n'
        "        elif isinstance(outcome, (str, OSError)) and outcome.args:\n"
        '            logger.error("c %s", outcome)\n'
        "        elif isinstance(outcome, str):\n"
        '            logger.error("d %s", outcome)\n'
        "        else:\n"
        '            logger.error("e %s", outcome)\n'
        "    if isinstance(item, errors.ConfigError):\n"
        "        copy = item\n"
        '        logger.error("f %s", copy)\n'
        '    logger.error("g %s", item)\n',
    )

    # WHEN
    uses = exception_uses(module)

    # THEN
    assert [(use.line, use.variable, use.allowed) for use in uses] == [
        (4, "outcome", False),
        (5, "outcome", True),
        (7, "outcome", False),
        (14, "copy", False),
    ]


_CLEAN_MODULE = """
import sentry_sdk
import traceback
from sentry_sdk import capture_exception

from api.assistant.agent.generation import raised_at


def work(
    message: str,
    count: int,
    handler: Callable[[Exception], None],
    cls: type[Exception],
    note: Annotated[str, "text"],
):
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
        frames = traceback.format_tb(e.__traceback__)
    logger.info("%s %s", message, count)
    logger.info("%s %s", handler, cls)
    logger.info("%s", note)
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
        its traceback, as a conditional expression and as True, type(e).__name__ in an f-string
        and as an argument, e.__class__.__name__, the class name of an expression built from e,
        raised_at(e) in extra, a listed sanitizer called with e, capture_exception(e),
        traceback.format_tb and a parameter annotated with a callable, a class of exceptions
        or Annotated[str, ...], and that logs an unannotated parameter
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
    THEN the type(failure).__name__ argument of the assistant route, the
        type(outcome).__name__ argument that follows an isinstance test in the startup checks
        and the exc_info=exc calls of the storage service are among them, and the count across
        api/ is above 40, so the parametrised test above cannot pass on an empty scan
    """
    # GIVEN/WHEN
    total = sum(len(exception_uses(module)) for module in _api_modules())
    startup = exception_uses(API_ROOT / "startup_checks.py")
    route = exception_uses(API_ROOT / "routes" / "assistant.py")
    storage = exception_uses(
        API_ROOT / "services" / "storage" / "railway_bucket_storage_service.py"
    )

    # THEN
    assert total > 40
    assert any(use.variable == "failure" and use.allowed for use in route)
    assert any(use.variable == "outcome" and use.allowed for use in startup)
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
