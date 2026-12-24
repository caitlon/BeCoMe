"""Structural guards for four rules of the API that nothing else enforces.

Each rule is a project convention that breaks without a sound: a list route
without a page cap works until a table grows, a record without an ``event`` is invisible
to the drain's index, a refusal raised as ``HTTPException`` reaches FastAPI's own handler,
which logs nothing, and a setting missing from the example env files is invisible to
whoever deploys. A reviewer cannot be relied on to notice an absence, so these tests do.

The raise rule covers ``api/routes/``, ``api/dependencies.py`` and ``api/current_user.py``,
and the log rule covers literal ``logger.<level>(...)`` calls. An allowlist entry carries the
reason; a stale entry fails too.
"""

import ast
import re
from collections.abc import Iterator
from functools import cache
from pathlib import Path
from textwrap import dedent
from typing import NamedTuple, get_origin

import pytest
from fastapi.dependencies.models import Dependant
from fastapi.openapi.utils import get_openapi
from fastapi.routing import APIRoute

from api.config import Settings
from api.pagination import MAX_OFFSET, PaginationParams
from tests.unit.api.test_route_authorization import _api_routes, _route_key

ROOT = Path(__file__).resolve().parents[3]
API_ROOT = ROOT / "api"
DEPENDENCY_MODULES = (API_ROOT / "dependencies.py", API_ROOT / "current_user.py")
FUNCTION_NODES = (ast.FunctionDef, ast.AsyncFunctionDef)
LOG_METHODS = frozenset({"debug", "info", "warning", "error", "exception", "critical", "log"})
MIN_LOG_CALLS = 100
MIN_HTTP_RAISES = 10
MIN_SETTINGS = 50
HANDLER_SNIPPET = """
def route():
    try:
        decode()
    except {caught} as e:
        raise HTTPException(401) from e
"""

# Raises that need no record before them, keyed "<file>:<function>:<raised expression>".
RAISES_NEEDING_NO_RECORD: dict[str, str] = {
    "api/routes/assistant.py:_frame:item": (
        "Passes on an exception the stream's queue carried; the except around it frames it "
        "through _error_frame, which logs it unless the service already has."
    ),
}

# Handlers whose direct raises need no record of their own, keyed (file, caught class).
LOGGED_ON_CONSTRUCTION: dict[tuple[str, str], str] = {
    ("api/current_user.py", "TokenError"): (
        "_reject in api/auth/jwt.py logs token_rejected when it builds the error, so a second "
        "record would double it."
    ),
}

# Settings with no example line, with why none belongs there: an example line invites
# setting the variable, which is wrong or moot for each of these.
UNDOCUMENTED_SETTINGS: dict[str, str] = {
    "ENVIRONMENT": "Derived from APP_ENV in Settings.__init__, which is the only selector.",
    "TESTING": "Set by the test runner (tests/unit/api/conftest.py), never by a deployer.",
    "RAILWAY_ENVIRONMENT_NAME": "Injected by Railway on every deployed service.",
    "API_VERSION": "Read from the installed package metadata, not configuration.",
    **dict.fromkeys(
        (
            "LANGSMITH_TRACING_V2",
            "LANGCHAIN_TRACING_V2",
            "LANGSMITH_TRACING",
            "LANGCHAIN_TRACING",
            "LANGSMITH_RUNS_ENDPOINTS",
            "LANGCHAIN_RUNS_ENDPOINTS",
        ),
        "The LangSmith library's own switch, read only so a deployed service can refuse it.",
    ),
}


def _relative(path: Path) -> str:
    """Render a path relative to the repository root, with forward slashes.

    :param path: A file under the repository.
    :return: The stable id used in messages and allowlist keys.
    """
    return path.relative_to(ROOT).as_posix()


def _logger_calls(tree: ast.AST) -> Iterator[ast.Call]:
    """Yield every ``logger.<level>(...)`` call in a syntax tree.

    :param tree: Parsed module, or any node inside one.
    :return: Iterator over the matching calls.
    """
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr in LOG_METHODS
            and isinstance(node.func.value, ast.Name)
            and node.func.value.id == "logger"
        ):
            yield node


def _has_event(call: ast.Call) -> bool:
    """Report whether a log call passes ``extra={...}`` holding the constant key ``"event"``.

    :param call: A logger call.
    :return: True when the ``extra`` dict literal has an ``"event"`` key.
    """
    return any(
        kw.arg == "extra"
        and isinstance(kw.value, ast.Dict)
        and any(isinstance(k, ast.Constant) and k.value == "event" for k in kw.value.keys)
        for kw in call.keywords
    )


def _has_pagination(dependant: Dependant) -> bool:
    """Report whether a route's dependency tree contains ``PaginationParams``.

    :param dependant: The route's resolved dependency tree.
    :return: True when ``PaginationParams`` appears anywhere in the tree.
    """
    return dependant.call is PaginationParams or any(
        _has_pagination(sub) for sub in dependant.dependencies
    )


def _list_routes() -> list[APIRoute]:
    """Collect the GET routes that answer with a list.

    :return: Routes whose response model (taken from the return annotation) is ``list[...]``.
    """
    gets = (r for r in _api_routes() if "GET" in (r.methods or ()))
    return [r for r in gets if get_origin(r.response_model) is list]


class _Raise(NamedTuple):
    """One ``raise`` inside a function, as the guard reads it.

    ``raised`` is the class name, None when the source does not name one. ``handler`` is the
    class of the ``except`` whose body holds the statement directly. ``logged`` says whether
    a record covers the raise.
    """

    function: str
    line: int
    expression: str
    raised: str | None
    handler: str | None
    logged: bool

    @property
    def needs_record(self) -> bool:
        """Report whether a record must cover the raise.

        :return: True for ``HTTPException``, and for an expression that names no class, which
            may carry one.
        """
        return self.raised in (None, "HTTPException")


@cache
def _http_exception_builders() -> frozenset[str]:
    """Name the functions under api/ that are annotated to return an ``HTTPException``.

    :return: Their names. Raising what one returns is raising an ``HTTPException``.
    """
    return frozenset(
        fn.name
        for path in API_ROOT.rglob("*.py")
        for fn in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
        if isinstance(fn, FUNCTION_NODES)
        and isinstance(fn.returns, ast.Name)
        and fn.returns.id == "HTTPException"
    )


def _class_name(expr: ast.expr | None) -> str | None:
    """Name the class an expression names or constructs.

    :param expr: ``X``, ``mod.X`` or a call of either.
    :return: ``X`` when it is written like a class, ``HTTPException`` for a function that
        builds one, else None. An all-uppercase name is a constant and may hold an instance.
    """
    if isinstance(expr, ast.Call):
        expr = expr.func
    name = getattr(expr, "id", None) or getattr(expr, "attr", None)
    if name in _http_exception_builders():
        return "HTTPException"
    return name if name and name[0].isupper() and not name.isupper() else None


def _logging_functions(body: list[ast.stmt]) -> set[str]:
    """Name the functions defined in a module or class body that hold a logger call.

    :param body: The statements of the module or class.
    :return: Their names.
    """
    return {fn.name for fn in body if isinstance(fn, FUNCTION_NODES) and any(_logger_calls(fn))}


def _logs(stmt: ast.stmt, helpers: set[str], methods: set[str]) -> bool:
    """Report whether a simple statement holds a logger call or a call of a function that logs.

    A statement with a block of its own (``if``, ``try``, ``def`` and the like) never counts,
    since its block need not run.

    :param stmt: A statement.
    :param helpers: Module-level functions of the same module that log.
    :param methods: Methods of the enclosing class that log.
    :return: True when the statement is simple and something in it logs.
    """
    if {"body", "cases"} & set(stmt._fields):
        return False
    if any(_logger_calls(stmt)):
        return True
    for node in ast.walk(stmt):
        if not isinstance(node, ast.Call):
            continue
        match node.func:
            case ast.Name(id=name) if name in helpers:
                return True
            case ast.Attribute(value=ast.Name(id="self" | "cls"), attr=name) if name in methods:
                return True
    return False


def _raise_sites(
    node: ast.AST,
    func: ast.FunctionDef | ast.AsyncFunctionDef | None = None,
    cls: ast.ClassDef | None = None,
) -> Iterator[
    tuple[
        ast.FunctionDef | ast.AsyncFunctionDef,
        ast.ClassDef | None,
        ast.Raise,
        list[ast.stmt],
        str | None,
    ]
]:
    """Yield each ``raise`` of an exception inside a function, with what surrounds it.

    A bare ``raise`` re-raises what something else raised, so it is not yielded.

    :param node: Node to walk.
    :param func: The function enclosing ``node``, if any.
    :param cls: The class enclosing ``node``, if any.
    :return: Iterator of ``(innermost function, enclosing class, raise, earlier statements of
        the same block, class of the except whose body the block is)``.
    """
    for _, value in ast.iter_fields(node):
        if not isinstance(value, list):
            continue
        for i, child in enumerate(value):
            if not isinstance(child, ast.AST):
                continue
            if isinstance(child, ast.Raise) and child.exc is not None and func is not None:
                handler = _class_name(node.type) if isinstance(node, ast.ExceptHandler) else None
                yield func, cls, child, value[:i], handler
            yield from _raise_sites(
                child,
                child if isinstance(child, FUNCTION_NODES) else func,
                child if isinstance(child, ast.ClassDef) else cls,
            )


def _judge(tree: ast.Module, file: str) -> Iterator[_Raise]:
    """Judge every ``raise`` inside the functions of one module.

    A name written like a class, or a call of one, raises that class. Any other expression
    may carry an ``HTTPException``, so it is held to the same rule.

    A raise is covered by an earlier simple statement of the same block (the branch or
    ``except`` body holding it) that holds a ``logger.<level>(...)`` call, a call of a
    module-level function of the same module that holds one, or ``self.<m>(...)`` /
    ``cls.<m>(...)`` of a method of the enclosing class that holds one. A direct statement of
    an ``except`` listed in LOGGED_ON_CONSTRUCTION is covered too.

    Known limits: a helper that logs on only some of its paths still counts, and so does an
    expression that logs conditionally; a ``raise`` outside a function is not seen.

    :param tree: The parsed module.
    :param file: Its path relative to the repository root.
    :return: Iterator over the judged raises.
    """
    helpers = _logging_functions(tree.body)
    for func, cls, node, before, handler in _raise_sites(tree):
        exc = node.exc
        assert exc is not None
        methods = _logging_functions(cls.body) if cls else set()
        logged = (file, handler) in LOGGED_ON_CONSTRUCTION or any(
            _logs(stmt, helpers, methods) for stmt in before
        )
        yield _Raise(func.name, node.lineno, ast.unparse(exc), _class_name(exc), handler, logged)


def _walked_modules() -> list[Path]:
    """List the modules the raise rule reads.

    :return: Every route module, and the dependency modules.
    """
    return [*sorted((API_ROOT / "routes").rglob("*.py")), *DEPENDENCY_MODULES]


def _judged_raises() -> dict[str, list[_Raise]]:
    """Judge the raises of every walked module.

    A dependency module that is gone fails the read, so the guard cannot skip it silently.

    :return: Each file mapped to its judged raises.
    """
    return {
        _relative(path): list(_judge(ast.parse(path.read_text(encoding="utf-8")), _relative(path)))
        for path in _walked_modules()
    }


def _unlogged_raises(judged: dict[str, list[_Raise]]) -> dict[str, list[int]]:
    """Key the raises that lack a record the way RAISES_NEEDING_NO_RECORD does.

    :param judged: Each file mapped to its judged raises.
    :return: ``<file>:<function>:<raised expression>`` mapped to the lines.
    """
    found: dict[str, list[int]] = {}
    for file, raises in judged.items():
        for r in raises:
            if r.needs_record and not r.logged:
                found.setdefault(f"{file}:{r.function}:{r.expression}", []).append(r.line)
    return found


def _builds_or_raises(node: ast.AST, name: str) -> bool:
    """Report whether a node calls or raises the class of that name.

    :param node: Any node.
    :param name: The class name.
    :return: True for ``name(...)`` or ``raise name``, bare or behind a module.
    """
    if isinstance(node, ast.Raise):
        return _class_name(node.exc) == name
    return isinstance(node, ast.Call) and _class_name(node) == name


def _hides(node: ast.AST, name: str) -> bool:
    """Report whether a node subclasses or renames the class of that name.

    :param node: Any node.
    :param name: The class name, which the rules match by.
    :return: True for ``class X(name)``, ``import name as X`` and ``X = name``, a tuple or an
        annotated assignment included.
    """
    match node:
        case ast.ClassDef(bases=bases):
            return any(_class_name(base) == name for base in bases)
        case ast.alias(name=imported, asname=str(asname)):
            return imported != asname and _class_name(ast.Name(imported)) == name
        case ast.Assign(value=value) | ast.AnnAssign(value=ast.expr() as value):
            values = value.elts if isinstance(value, ast.Tuple) else [value]
            return any(_class_name(v) == name for v in values if not isinstance(v, ast.Call))
    return False


def _settings_env_names() -> set[str]:
    """Collect the environment variable of every ``Settings`` field.

    A field is read from its upper-cased name unless it declares a string ``validation_alias``.

    :return: The variable names.
    """
    return {
        (f.validation_alias if isinstance(f.validation_alias, str) else name).upper()
        for name, f in Settings.model_fields.items()
    }


def _documented_env_names() -> set[str]:
    """Collect the names with a ``NAME=`` line, commented out or not, in the example env files.

    :return: Variable names found in ``env/.env*.example`` and ``docker/.env.example``.
    """
    files = [*(ROOT / "env").glob(".env*.example"), ROOT / "docker" / ".env.example"]
    text = "\n".join(f.read_text(encoding="utf-8") for f in files)
    return set(re.findall(r"^#?\s*([A-Z][A-Z0-9_]*)=", text, re.MULTILINE))


class TestListRoutesPaginate:
    """A list endpoint cannot return an unbounded result set."""

    def test_there_are_list_routes_to_check(self):
        """
        GIVEN the application factory
        WHEN GET routes answering with a list are collected
        THEN some are found, so the guard below is not vacuously true
        """
        assert _list_routes(), "no list GET routes found, so the guard below would pass vacuously"

    def test_every_list_route_takes_pagination_params(self):
        """
        GIVEN every GET route whose response is a list
        WHEN its dependency tree is inspected
        THEN PaginationParams is part of it

        Take ``pagination: Annotated[PaginationParams, Depends()]``: its cap is what stops
        one request pulling every row as projects and opinions grow.
        """
        unpaginated = [_route_key(r) for r in _list_routes() if not _has_pagination(r.dependant)]

        assert not unpaginated, f"list routes without PaginationParams: {unpaginated}"

    def test_every_list_route_bounds_its_offset(self):
        """
        GIVEN every GET route whose response is a list
        WHEN its OpenAPI ``offset`` query parameter is read
        THEN it declares a maximum no larger than MAX_OFFSET

        An unbounded offset reaches the database and overflows its integer type.
        """
        schema = get_openapi(title="invariants", version="0", routes=list(_api_routes()))
        unbounded = []
        for route in _list_routes():
            parameters = schema["paths"][route.path]["get"].get("parameters", [])
            offset = next((p for p in parameters if p["name"] == "offset"), None)
            maximum = offset["schema"].get("maximum") if offset else None
            if maximum is None or maximum > MAX_OFFSET:
                unbounded.append(_route_key(route))

        assert not unbounded, f"list routes whose offset is not bounded by MAX_OFFSET: {unbounded}"


class TestEveryLogCallCarriesAnEvent:
    """A record without an ``event`` cannot be indexed or counted in the drain."""

    def test_every_logger_call_passes_an_event(self):
        """
        GIVEN every logger call under api/
        WHEN its ``extra`` argument is read from the syntax tree
        THEN it is a dict literal with an ``"event"`` key

        A plausible call count is asserted too, or a broken walker would pass.
        """
        total = 0
        missing: list[str] = []
        for path in sorted(API_ROOT.rglob("*.py")):
            for call in _logger_calls(ast.parse(path.read_text(encoding="utf-8"))):
                total += 1
                if not _has_event(call):
                    missing.append(f"{_relative(path)}:{call.lineno}")

        assert total > MIN_LOG_CALLS, f"only {total} logger calls found, the walker is broken"
        assert not missing, f"logger calls without extra={{'event': ...}}: {missing}"


class TestRoutesThatRaiseHttpExceptionLog:
    """A refusal raised as HTTPException bypasses the domain handler, so it logs itself."""

    def test_every_http_exception_raise_is_preceded_by_a_log(self):
        """
        GIVEN every ``raise`` in the routes and the dependency modules that is, or may be,
            an HTTPException
        WHEN what precedes it is searched for a record
        THEN a record covers it, by the rules of ``_judge``, or RAISES_NEEDING_NO_RECORD says
            why none is needed

        FastAPI's own handler logs nothing, so without this a refusal leaves no trace.
        Raise a ``BeCoMeAPIError`` subclass instead, or log before raising.
        """
        judged = _judged_raises()
        refusals = {
            file: sum(r.raised == "HTTPException" for r in raises)
            for file, raises in judged.items()
        }
        dependencies = {_relative(path) for path in DEPENDENCY_MODULES}
        in_routes = sum(n for file, n in refusals.items() if file not in dependencies)
        silent = sorted(file for file in dependencies if not refusals[file])
        unlogged = {
            key: lines
            for key, lines in _unlogged_raises(judged).items()
            if key not in RAISES_NEEDING_NO_RECORD
        }

        assert in_routes >= MIN_HTTP_RAISES, f"only {in_routes} raises in routes, walker broken"
        assert not silent, f"no HTTPException raise found in {silent}, walker broken"
        assert not unlogged, f"HTTPException may be raised with no log before it: {unlogged}"

    def test_the_exemption_lists_have_no_stale_entries(self):
        """
        GIVEN the two exemption lists of the raise rule
        WHEN they are matched against the raises in the code
        THEN each entry still matches one
        """
        judged = _judged_raises()
        handled = {
            (file, r.handler) for file, raises in judged.items() for r in raises if r.needs_record
        }

        stale_raises = sorted(RAISES_NEEDING_NO_RECORD.keys() - _unlogged_raises(judged).keys())
        stale_handlers = sorted(LOGGED_ON_CONSTRUCTION.keys() - handled)

        assert not stale_raises, f"RAISES_NEEDING_NO_RECORD matching no raise: {stale_raises}"
        assert not stale_handlers, f"handlers holding no such raise: {stale_handlers}"

    def test_no_other_module_raises_http_exception(self):
        """
        GIVEN every module under api/ that the raise rule does not read
        WHEN its calls and raises are searched
        THEN none is of HTTPException, so a new module cannot slip past the rule
        """
        walked = set(_walked_modules())
        stray = sorted(
            {
                f"{_relative(path)}:{node.lineno}"
                for path in API_ROOT.rglob("*.py")
                if path not in walked
                for node in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
                if _builds_or_raises(node, "HTTPException")
            }
        )

        assert not stray, f"add the module to DEPENDENCY_MODULES: {stray}"

    def test_http_exception_keeps_its_name(self):
        """
        GIVEN every module under api/
        WHEN its classes, imports and assignments are searched
        THEN none subclasses or renames HTTPException, which the raise rule matches by name
        """
        hidden = [
            f"{_relative(path)}:{node.lineno}"
            for path in sorted(API_ROOT.rglob("*.py"))
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
            if _hides(node, "HTTPException")
        ]

        assert not hidden, f"HTTPException under another name, unseen by the rule: {hidden}"

    @pytest.mark.parametrize(
        ("source", "hidden"),
        [
            ("class Forbidden(fastapi.HTTPException): pass", True),
            ("from fastapi import HTTPException as Refusal", True),
            ("Refusal = HTTPException", True),
            ("Refusal = fastapi.HTTPException", True),
            ("Refusal: type[HTTPException] = HTTPException", True),
            ("Refusal, Other = HTTPException, ValueError", True),
            ("refuse = unauthorized", True),
            ("from api.current_user import unauthorized as refuse", True),
            ("from api.current_user import unauthorized", False),
            ("from fastapi import HTTPException", False),
            ("from fastapi import HTTPException as HTTPException", False),
            ("error = HTTPException(401)", False),
        ],
    )
    def test_sees_a_class_under_another_name(self, source, hidden):
        """
        GIVEN a line of source
        WHEN it is searched for a subclass or another name of HTTPException
        THEN only a line that makes one is reported
        """
        found = any(_hides(node, "HTTPException") for node in ast.walk(ast.parse(source)))

        assert found is hidden

    @pytest.mark.parametrize(
        ("source", "raises"),
        [
            ("raise unauthorized('no')", True),
            ("error = current_user.unauthorized('no')", True),
            ("raise authorized('no')", False),
        ],
    )
    def test_a_function_that_builds_one_counts_as_http_exception(self, source, raises):
        """
        GIVEN a line that calls a function
        WHEN it is searched for an HTTPException
        THEN a function under api/ annotated to return one counts, and no other does
        """
        found = any(_builds_or_raises(n, "HTTPException") for n in ast.walk(ast.parse(source)))

        assert found is raises

    def test_every_token_error_is_built_by_the_logging_helper(self):
        """
        GIVEN every module under api/
        WHEN the places that build, raise or subclass TokenError are collected
        THEN all are inside ``_reject`` of api/auth/jwt.py, which logs

        This is what lets an ``except TokenError`` raise without a record of its own.
        """
        inside: set[str] = set()
        outside: set[str] = set()
        for path in sorted(API_ROOT.rglob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            helper: set[ast.AST] = set()
            if _relative(path) == "api/auth/jwt.py":
                reject = next(
                    fn
                    for fn in tree.body
                    if isinstance(fn, ast.FunctionDef) and fn.name == "_reject"
                )
                assert any(_logger_calls(reject)), "_reject no longer logs"
                helper = set(ast.walk(reject))
            for node in ast.walk(tree):
                # ``except TokenError`` catches a subclass too, built with or without a record.
                if _hides(node, "TokenError") or _builds_or_raises(node, "TokenError"):
                    found = inside if node in helper else outside
                    found.add(f"{_relative(path)}:{node.lineno}")

        assert inside, "no TokenError built in _reject, the walker is broken"
        assert not outside, f"TokenError used outside _reject: {sorted(outside)}"

    @pytest.mark.parametrize(
        ("source", "file", "flagged"),
        [
            pytest.param(
                """
                def route():
                    logger.info("refused")
                    raise HTTPException(404)
                """,
                "api/routes/x.py",
                [False],
                id="logged-directly",
            ),
            pytest.param(
                """
                def _refused():
                    logger.info("refused")

                def route():
                    _refused()
                    raise fastapi.HTTPException(404)
                """,
                "api/routes/x.py",
                [False],
                id="module-helper",
            ),
            pytest.param(
                """
                class Guard:
                    def _refused(self):
                        logger.info("refused")

                    def __call__(self):
                        self._refused()
                        raise HTTPException(404)
                """,
                "api/x.py",
                [False],
                id="self-method",
            ),
            pytest.param(
                """
                class Guard:
                    def _refused(self):
                        pass

                    def __call__(self):
                        self._refused()
                        raise HTTPException(404)
                """,
                "api/x.py",
                [True],
                id="self-method-that-does-not-log",
            ),
            pytest.param(
                """
                def route():
                    raise ValueError("a")
                """,
                "api/routes/x.py",
                [False],
                id="another-class",
            ),
            pytest.param(
                """
                def _plain():
                    pass

                def route():
                    _plain()
                    raise HTTPException(404)
                """,
                "api/routes/x.py",
                [True],
                id="helper-that-does-not-log",
            ),
            pytest.param(
                """
                class Guard:
                    def _refused(self):
                        logger.info("refused")

                    def __call__(self, other):
                        other._refused()
                        raise HTTPException(404)
                """,
                "api/x.py",
                [True],
                id="method-of-another-object",
            ),
            pytest.param(
                """
                class Guard:
                    @classmethod
                    def _refused(cls):
                        logger.info("refused")

                    @classmethod
                    def check(cls):
                        cls._refused()
                        raise HTTPException(404)
                """,
                "api/x.py",
                [False],
                id="cls-method",
            ),
            pytest.param(
                """
                def route():
                    raise HTTPException(404)
                    logger.info("refused")
                """,
                "api/routes/x.py",
                [True],
                id="log-after-the-raise",
            ),
            pytest.param(
                """
                def route(error):
                    raise error
                """,
                "api/routes/x.py",
                [True],
                id="name",
            ),
            pytest.param(
                """
                def route(error):
                    logger.info("refused")
                    raise error from None
                """,
                "api/routes/x.py",
                [False],
                id="name-logged",
            ),
            pytest.param(
                """
                def route():
                    raise NOT_FOUND
                """,
                "api/routes/x.py",
                [True],
                id="constant",
            ),
            pytest.param(
                """
                def route():
                    raise _not_found()
                """,
                "api/routes/x.py",
                [True],
                id="function-call",
            ),
            pytest.param(
                HANDLER_SNIPPET.format(caught="TokenError"),
                "api/current_user.py",
                [False],
                id="token-error-handler",
            ),
            pytest.param(
                HANDLER_SNIPPET.format(caught="TokenError"),
                "api/routes/x.py",
                [True],
                id="token-error-handler-elsewhere",
            ),
            pytest.param(
                HANDLER_SNIPPET.format(caught="(TokenError, ValueError)"),
                "api/current_user.py",
                [True],
                id="token-error-in-a-tuple",
            ),
            pytest.param(
                """
                def route(user):
                    if user:
                        logger.info("seen")
                    else:
                        raise HTTPException(404)
                """,
                "api/routes/x.py",
                [True],
                id="log-in-another-branch",
            ),
            pytest.param(
                """
                def route(user):
                    if user:
                        logger.info("seen")
                    raise HTTPException(404)
                """,
                "api/routes/x.py",
                [True],
                id="log-in-an-earlier-if",
            ),
            pytest.param(
                """
                def route():
                    def later():
                        logger.info("seen")

                    raise HTTPException(404)
                """,
                "api/routes/x.py",
                [True],
                id="log-in-an-earlier-nested-function",
            ),
            pytest.param(
                """
                def route():
                    try:
                        work()
                    except ValueError:
                        raise
                """,
                "api/routes/x.py",
                [],
                id="bare-raise",
            ),
        ],
    )
    def test_judges_a_raise(self, source, file, flagged):
        """
        GIVEN a source snippet with a ``raise``
        WHEN it is judged as the given file
        THEN the raise is flagged when it may be an HTTPException and no record covers it
        """
        judged = _judge(ast.parse(dedent(source)), file)

        assert [r.needs_record and not r.logged for r in judged] == flagged


class TestEverySettingIsDocumented:
    """A setting a deployer cannot find in the example env files is a setting nobody sets."""

    def test_every_setting_has_an_example_line_or_a_reason(self):
        """
        GIVEN every field of Settings
        WHEN its variable is looked up in the example env files
        THEN it has a ``NAME=`` line there or an entry in UNDOCUMENTED_SETTINGS
        """
        settings, documented = _settings_env_names(), _documented_env_names()
        missing = sorted(settings - documented - UNDOCUMENTED_SETTINGS.keys())

        assert len(settings) > MIN_SETTINGS, f"only {len(settings)} Settings fields found"
        assert len(documented) > MIN_SETTINGS, f"only {len(documented)} names in the examples"
        assert not missing, f"settings absent from the example env files: {missing}"

    def test_the_exemption_list_has_no_stale_entries(self):
        """
        GIVEN the exemptions declared above
        WHEN they are matched against Settings
        THEN each one is still a Settings field
        """
        stale = sorted(UNDOCUMENTED_SETTINGS.keys() - _settings_env_names())

        assert not stale, f"exemptions naming settings that no longer exist: {stale}"
