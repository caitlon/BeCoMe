"""LangSmith tracing for the assistant agent, opt-in through one setting.

A chat turn is recorded only when it certainly holds nothing of a project: tracing is on, the
mode is ``workflow`` and the turn names no project (see :func:`start_turn`). LangSmith then gets
the text of the question, the history, the documents found, the model calls and the answer. For
any other turn no run is made, whether it is streamed or not, answers, fails or is cancelled.
``assistant_langsmith_enabled`` is the only switch, in every environment, and a deployed service
may use only the EU endpoint (Settings refuses the rest). With it off, which is the default,
nothing is traced and nothing leaves the machine, whatever the LangSmith library's own
environment variables say.

A recorded turn is one trace: :func:`start_turn` opens a root run in ``prepare``, and the scope
of each phase (prepare, then generation) hangs its runs under it until :func:`end_turn`.

The client is the library's own ``langsmith.Client``. It queues each run and sends it from a
background thread of its own, so the runs go out while the turn runs, not at its end, and
LangSmith, slow or failing, neither holds up a turn nor fails it. A process that dies mid-turn
leaves only what was already sent. The library drops the text of streamed tokens before it
sends a run.
"""

import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import langsmith as ls
from langsmith.run_trees import RunTree

from api.config import Settings

# The longest the application waits for pending traces to reach LangSmith on shutdown.
_FLUSH_TIMEOUT_SECONDS = 10.0

# The one client of the process. It batches traces on a background thread, so building
# one per turn would start a thread per turn and lose the batching.
_client: ls.Client | None = None


def _new_client(**kwargs: Any) -> ls.Client:
    """Build a client; the one place a test replaces the client class.

    :param kwargs: The library's client arguments.
    :return: The client.
    """
    return ls.Client(**kwargs)


def _shared_client(settings: Settings) -> ls.Client:
    """Return the process's LangSmith client, building it on first use.

    The client is built from the settings alone: the key and the endpoint are never
    taken from ``LANGSMITH_API_KEY`` or ``LANGSMITH_ENDPOINT`` in the environment, so
    the data region is a setting rather than whatever the shell happens to hold. The
    settings of a process do not change, so the client is not rebuilt when they are
    read again.

    :param settings: Application settings, with tracing enabled.
    :return: The shared client.
    """
    global _client
    if _client is None:
        key = settings.assistant_langsmith_api_key
        _client = _new_client(
            api_key=key.get_secret_value() if key else None,
            api_url=settings.assistant_langsmith_endpoint,
        )
    return _client


def shutdown_tracing() -> None:
    """Flush pending traces and drop the shared client, for application shutdown.

    Does nothing when no client was built. A later scope builds a new client. The queued
    runs are sent first, for at most the flush timeout.
    """
    global _client
    client, _client = _client, None
    if client is not None:
        client.cleanup(timeout=_FLUSH_TIMEOUT_SECONDS)


@contextmanager
def tracing_scope(settings: Settings, parent: RunTree | None = None) -> Iterator[None]:
    """Scope LangSmith tracing to one phase of a recorded turn, off everywhere else.

    Only a turn that :func:`start_turn` recorded is traced. Without its root run, and with
    ``assistant_langsmith_enabled`` off, the scope switches tracing off explicitly. That holds
    even when the process environment carries ``LANGSMITH_TRACING=true`` or
    ``LANGCHAIN_TRACING_V2=true``, so nothing inside the scope starts a trace of its own.

    For a recorded turn, tracing is scoped to this one call rather than switched on
    process-wide.

    :param settings: Application settings.
    :param parent: The turn's root run from :func:`start_turn`, or None for a turn that is not
        recorded. The runs made inside the scope become its children.
    :return: A context manager that traces what runs inside it under the parent and
        suppresses tracing when there is none.
    """
    if parent is None or not settings.assistant_langsmith_enabled:
        with ls.tracing_context(enabled=False):
            yield
        return
    with ls.tracing_context(
        client=_shared_client(settings),
        project_name=settings.assistant_langsmith_project,
        parent=parent,
        enabled=True,
    ):
        yield


def _may_record(settings: Settings, project_ids: tuple[uuid.UUID | str | None, ...]) -> bool:
    """Tell whether a turn certainly holds nothing of a project, so it may be recorded.

    Tracing is on, the mode is ``workflow``, which has no tools, and neither the request nor
    the turn's context names a project. In the modes with tools a tool may read a project at any
    moment of a turn, so nothing is known when the turn starts and no turn is recorded.

    The history of a turn without a project holds none of a project's turns. The chat panel
    keeps one conversation per project and one for the general window (``storageKeyFor`` in
    ``frontend/src/components/assistant/history-storage.ts``), and this rule leans on it. In a
    mode with tools the general conversation may hold what a tool read of a project, and a browser
    tab keeps it after a change of the mode. A deployed service refuses those modes, so there the
    history of a general conversation is free of projects.

    :param settings: Application settings.
    :param project_ids: The request's project and the context's.
    :return: Whether the turn may be recorded.
    """
    return (
        settings.assistant_langsmith_enabled
        and settings.assistant_mode == "workflow"
        and all(project_id is None for project_id in project_ids)
    )


def start_turn(
    settings: Settings,
    question: str,
    *,
    project_ids: tuple[uuid.UUID | str | None, ...],
) -> RunTree | None:
    """Open the root run of an assistant turn, if the turn may be recorded.

    The root run is queued for the shared client's background thread, so the caller does not
    wait for LangSmith.

    :param settings: Application settings.
    :param question: The user's message, the run's input.
    :param project_ids: The request's project and the context's; a turn that names either is
        not recorded.
    :return: The root run, or None when the turn is not recorded (see :func:`_may_record`).
    """
    if not _may_record(settings, project_ids):
        return None
    run = RunTree(
        name="assistant_turn",
        run_type="chain",
        inputs={"question": question},
        project_name=settings.assistant_langsmith_project,
        ls_client=_shared_client(settings),
    )
    run.post()
    return run


def end_turn(
    run: RunTree | None, *, outputs: dict[str, str] | None = None, error: str | None = None
) -> None:
    """Close a turn's root run, once; None is left alone.

    A run already closed is left alone, so the first outputs or error stand.

    :param run: The root run from :func:`start_turn`.
    :param outputs: What the turn produced, on success.
    :param error: The name of the exception that ended the turn, on failure.
    """
    if run is None or run.end_time is not None:
        return
    run.end(outputs=outputs, error=error)
    run.patch()


@contextmanager
def ending_turn(run: RunTree | None) -> Iterator[None]:
    """Close the turn's root run when the block exits, with the error if it raised.

    Cancellation and a closed generator count: a client that disconnects mid-stream ends
    the turn with ``GeneratorExit`` or ``CancelledError`` as its error. A block that
    reaches its end without calling :func:`end_turn` closes the run with no outputs.

    :param run: The root run from :func:`start_turn`, or None.
    """
    try:
        yield
    except BaseException as exc:
        end_turn(run, error=type(exc).__name__)
        raise
    finally:
        end_turn(run)
