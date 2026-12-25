#!/usr/bin/env python3
"""Retrieval-quality eval: hit@1/3/5, MRR, and nDCG@5 over the golden set.

Answers the retrieval-only half of the golden set (scripts/assistant/golden_set.jsonl):
does search find a chunk from the right document at all, regardless of what an LLM
would eventually say about it. The answer evaluation adds the answer-quality half
(fact/citation grading, LangSmith experiments) on top of a running assistant.

    uv run python scripts/assistant/eval_retrieval.py \\
        --collection docs_markdown_headers_500_o10_captions_bge_m3

This command measures the assistant's own search (``retrieval_config``). The flags
--mode, --query-transform, --k, --candidates, --word-weight, --rerank and --no-rerank try
another one; each replaces only what it names.

The model gets the first k passages of a search. hit@5 and nDCG@5 look at the first five
of the same merged list: each question is searched once, and each ranking gives the merge
as many passages as in the measured search (candidates), so the first k are the ones the
model gets. MRR is over the same list. The list can be shorter than five with --candidates
below five, and with --mode bm25, which finds only passages that share a word with the query.

Needs the "assistant" extra, a running embedding llama-server and, for the query
translation, the chat llama-server. --rerank also needs the reranker llama-server.
scripts/assistant/run-llama-servers.sh starts the model servers.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import psycopg
from psycopg.errors import UndefinedTable

from api.assistant.errors import MissingFileError, SetupError
from api.assistant.rag.corpus import build_manifest
from api.assistant.rag.models import LlamaServerReranker, make_chat_model, make_embeddings
from api.assistant.rag.retrieval import (
    DocsRetriever,
    RetrievalConfig,
    RetrievedChunk,
    retrieval_config,
)
from api.assistant.rag.store import make_engine, open_store
from api.config import Settings, get_settings
from api.error_hooks import install_process_hooks


def _title_to_path(repo_root: Path) -> dict[str, str]:
    """Map each public corpus source's title to its repo-relative path.

    RetrievedChunk carries a title, not a path (contract, retrieval.py); this is the
    one place that resolves a chunk back to the file a golden-set entry names.

    :param repo_root: Repository root.
    :return: {title: repo-relative path}, public layer only (the golden set's
        questions are all answerable from public docs).
    :raises SetupError: If two public sources share the same title - this mapping
        could then not tell which path a chunk with that title actually came from.
    """
    sources = build_manifest(repo_root=repo_root, private_dirs=[])
    title_to_path: dict[str, str] = {}
    for source in sources:
        if source.layer != "public":
            continue
        path = source.path.relative_to(repo_root).as_posix()
        if source.title in title_to_path:
            raise SetupError(
                f"two public corpus sources share a title ({title_to_path[source.title]} and "
                f"{path}); give one of them a distinct heading"
            )
        title_to_path[source.title] = path
    return title_to_path


def _load_golden_set(path: Path) -> list[dict[str, Any]]:
    """Read the golden set JSONL into plain dicts (one per non-blank line).

    :param path: Path to golden_set.jsonl.
    :return: One dict per entry, in file order.
    :raises MissingFileError: If the file does not exist.
    :raises SetupError: If the path is a folder, or a line is not valid JSON. The message has
        the number of the line only.
    """
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        raise MissingFileError(f"golden set not found: {path}") from None
    except IsADirectoryError:
        raise SetupError(f"golden set is a folder, not a file: {path}") from None
    entries = []
    for number, line in enumerate(lines, start=1):
        if line.strip():
            try:
                entries.append(json.loads(line))
            except json.JSONDecodeError:
                raise SetupError(f"line {number} of {path} is not valid JSON") from None
    return entries


def _dcg(relevances: list[int]) -> float:
    """Discounted cumulative gain over a binary relevance sequence, rank 1 first.

    :param relevances: 1 where a result is relevant, 0 otherwise, in rank order.
    :return: The DCG value.
    """
    return sum(rel / math.log2(rank + 2) for rank, rel in enumerate(relevances))


def _ndcg_at_5(relevances: list[int], gold_count: int) -> float:
    """Normalized DCG at 5: DCG divided by the best DCG the gold sources allow.

    The ideal ranking holds min(gold_count, 5) relevant results at the top, so a
    query with several gold sources is not scored as perfect after finding only one.

    :param relevances: 1 where a result is the first retrieved chunk of a gold source,
        0 otherwise, in rank order.
    :param gold_count: How many distinct gold sources the query has.
    :return: 0.0 if gold_count is 0 (no ideal DCG to divide by).
    """
    ideal = _dcg([1] * min(gold_count, 5))
    return _dcg(relevances[:5]) / ideal if ideal > 0 else 0.0


def _evaluate_query(
    chunks: list[RetrievedChunk], gold_paths: frozenset[str], title_to_path: dict[str, str]
) -> dict[str, bool | float]:
    """Score one query's retrieved chunks against its gold sources.

    A chunk is relevant when the path its title resolves to is one of the query's gold
    sources and no earlier chunk came from that source: each gold source is credited
    once, at its best rank, so repeated chunks of one document cannot inflate nDCG@5.
    Section-level precision is for a human reading the golden set, not a criterion this
    scoring enforces.

    :param chunks: DocsRetriever.search()'s result, most relevant first.
    :param gold_paths: The repo-relative paths this query should have retrieved.
    :param title_to_path: _title_to_path()'s mapping, for resolving chunk.title.
    :return: hit_at_1/3/5 (bool), reciprocal_rank and ndcg_at_5 (float).
    """
    seen: set[str] = set()
    relevances = []
    for chunk in chunks:
        path = title_to_path.get(chunk.title)
        if path in gold_paths and path not in seen:
            seen.add(path)
            relevances.append(1)
        else:
            relevances.append(0)
    first_hit_rank = next((rank + 1 for rank, rel in enumerate(relevances) if rel), None)
    return {
        "hit_at_1": bool(relevances[:1] and relevances[0]),
        "hit_at_3": any(relevances[:3]),
        "hit_at_5": any(relevances[:5]),
        "reciprocal_rank": 1.0 / first_hit_rank if first_hit_rank else 0.0,
        "ndcg_at_5": _ndcg_at_5(relevances, len(gold_paths)),
    }


async def _evaluate(
    entries: list[dict[str, Any]], retriever: DocsRetriever, title_to_path: dict[str, str]
) -> dict[str, Any]:
    """Run every golden-set entry through the retriever and aggregate the metrics.

    :param entries: Parsed golden-set rows (_load_golden_set).
    :param retriever: The DocsRetriever to evaluate.
    :param title_to_path: _title_to_path()'s mapping.
    :return: {"per_query": [...], "hit_at_1": ..., "hit_at_3": ..., "hit_at_5": ...,
        "mrr": ..., "ndcg_at_5": ...} - the last five averaged over all entries.
    :raises SetupError: If entries is empty (an empty or blank golden set) - there
        would be nothing to average, and dividing by the query count would otherwise
        raise ZeroDivisionError instead of a message that says what is actually wrong.
    """
    if not entries:
        raise SetupError("the golden set is empty; nothing to evaluate")
    per_query = []
    for entry in entries:
        gold_paths = frozenset(source["path"] for source in entry["gold_sources"])
        chunks = await retriever.search(entry["question"])
        row = _evaluate_query(chunks, gold_paths, title_to_path)
        per_query.append(
            {"id": entry["id"], "category": entry["category"], "lang": entry["lang"], **row}
        )
    count = len(per_query)
    return {
        "per_query": per_query,
        "hit_at_1": sum(row["hit_at_1"] for row in per_query) / count,
        "hit_at_3": sum(row["hit_at_3"] for row in per_query) / count,
        "hit_at_5": sum(row["hit_at_5"] for row in per_query) / count,
        "mrr": sum(row["reciprocal_rank"] for row in per_query) / count,
        "ndcg_at_5": sum(row["ndcg_at_5"] for row in per_query) / count,
    }


async def _fetch_collection_row(
    vector_db_url: str, name: str
) -> tuple[str | None, str | None] | None:
    """Read one collection's app/corpus version from the assistant_collections registry.

    Uses its own connection, the same pattern pipeline.py's _publish_collection uses,
    rather than the langchain PGEngine pool: assistant_collections is a plain table the
    ingest pipeline manages directly, outside langchain-postgres.

    :param vector_db_url: Settings.assistant_vector_db_url.
    :param name: The collection's table name (assistant_collections.name).
    :return: (app_version, corpus_version) for that collection, or None when there is
        no registry row for it - either the table has never been created (nothing has
        been ingested anywhere yet), or this particular collection was never recorded.
    """
    dsn = vector_db_url.replace("postgresql+psycopg://", "postgresql://")
    async with await psycopg.AsyncConnection.connect(dsn) as conn:
        try:
            cursor = await conn.execute(
                "SELECT app_version, corpus_version FROM assistant_collections WHERE name = %s",
                (name,),
            )
        except UndefinedTable:
            return None
        row = await cursor.fetchone()
    return (row[0], row[1]) if row is not None else None


def _require_collection_versions(
    row: tuple[str | None, str | None] | None, name: str
) -> tuple[str | None, str | None]:
    """Fail loudly on a missing registry row, instead of writing an untraceable report.

    :param row: _fetch_collection_row()'s result.
    :param name: The collection name, for the error message.
    :return: row, unwrapped.
    :raises SetupError: If row is None - a report with no app_version or corpus_version
        cannot be traced back to what corpus and application code produced it, which is
        the reason assistant_collections records them in the first place (pipeline.py).
    """
    if row is None:
        raise SetupError(
            f"no assistant_collections registry row for collection {name!r}; run the "
            "ingest CLI for it first, so this report can be traced to an app and corpus "
            "version"
        )
    return row


def _finalize_report(
    metrics: dict[str, Any],
    collection: str,
    app_version: str | None,
    corpus_version: str | None,
    config: RetrievalConfig,
    query_model: str,
) -> dict[str, Any]:
    """Attach the collection, its registry versions, and the retrieval settings used.

    Kept pure and separate from _fetch_collection_row, so the report shape (what every
    measured number must carry, per the plan's global constraint) is unit-testable
    without a database connection. Recording the retrieval settings next to the
    versions lets two reports of the same collection, measured under different
    settings, be told apart.

    :param metrics: _evaluate()'s result.
    :param collection: The collection name that was evaluated.
    :param app_version: assistant_collections.app_version for this collection.
    :param corpus_version: assistant_collections.corpus_version for this collection.
    :param config: The retrieval settings this run measured.
    :param query_model: The model that transforms queries, recorded only when config
        transforms them, because it changes the numbers.
    :return: A new dict: metrics plus "collection", "app_version", "corpus_version",
        "mode", "rerank", "query_transform", "k", "candidates", "word_weight" and
        "query_model".
    """
    return {
        **metrics,
        "collection": collection,
        "app_version": app_version,
        "corpus_version": corpus_version,
        "mode": config.mode,
        "rerank": config.rerank,
        "query_transform": config.query_transform,
        "k": config.k,
        "candidates": config.candidates,
        "word_weight": config.word_weight,
        "query_model": query_model if config.query_transform != "none" else None,
    }


def _build_retrieval_config(args: argparse.Namespace, settings: Settings) -> RetrievalConfig:
    """Start from the assistant's retrieval config and apply the flags that were given.

    A given k takes the place of the setting, so the candidates follow it as they do in the
    assistant's own search.

    :param args: Parsed arguments (see _parse_args); None means the flag was not given.
    :param settings: Application settings.
    :return: The retrieval config to evaluate.
    """
    named = ("mode", "k", "rerank", "query_transform", "candidates", "word_weight")
    flags = {name: getattr(args, name) for name in named if getattr(args, name) is not None}
    if args.k is not None:
        settings = settings.model_copy(update={"assistant_retrieval_k": args.k})
    return replace(retrieval_config(settings), **flags)


def _scoring_config(config: RetrievalConfig) -> RetrievalConfig:
    """Return the config to search with, so one search gives both what is scored.

    hit@5 and nDCG@5 need five passages. What the merge is given depends on candidates and
    not on k, so the first config.k passages are the ones the assistant gets.

    :param config: The measured config.
    :return: config asking for at least five passages.
    """
    return replace(config, k=max(config.k, 5))


def _positive_int(text: str) -> int:
    """Parse a whole number of at least one, for --k and --candidates.

    k=0 would cut every result list to nothing and write a report in which each query
    reads as a miss, so the parser refuses it instead.

    :param text: The raw command-line value.
    :return: The parsed number.
    :raises argparse.ArgumentTypeError: If text is not a whole number of at least one.
    """
    try:
        value = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"{text!r} is not a whole number") from None
    if value < 1:
        raise argparse.ArgumentTypeError(f"{value} is less than 1")
    return value


def _positive_float(text: str) -> float:
    """Parse a finite number above zero, for --word-weight.

    :param text: The raw command-line value.
    :return: The parsed number.
    :raises argparse.ArgumentTypeError: If text is not a finite number above zero.
    """
    try:
        value = float(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"{text!r} is not a number") from None
    if not (math.isfinite(value) and value > 0):
        raise argparse.ArgumentTypeError(f"{value} is not a finite number above 0")
    return value


def _parse_args() -> argparse.Namespace:
    """Parse CLI arguments for one retrieval eval run."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--collection", required=True, help="Collection table name to evaluate")
    parser.add_argument(
        "--golden-set",
        default=None,
        help="Path to the golden set JSONL (default: scripts/assistant/golden_set.jsonl)",
    )
    parser.add_argument(
        "--mode",
        choices=["bm25", "dense", "hybrid"],
        help="Retrieval mode to evaluate (default: the assistant's own)",
    )
    parser.add_argument(
        "--rerank",
        action=argparse.BooleanOptionalAction,
        help="Rerank candidates before truncating to k (default: the assistant's own)",
    )
    parser.add_argument(
        "--query-transform",
        choices=["none", "translate_en", "multi_query", "hyde"],
        dest="query_transform",
        help="Query transform to apply before retrieval (default: the assistant's own)",
    )
    parser.add_argument(
        "--k",
        type=_positive_int,
        help="Number of chunks the model gets, at least 1 (default: the assistant's own)",
    )
    parser.add_argument(
        "--candidates",
        type=_positive_int,
        help="Passages each ranking gives to the merge, at least 1 (default: the assistant's own)",
    )
    parser.add_argument(
        "--word-weight",
        type=_positive_float,
        help="Weight of the word ranking against the meaning one (default: the assistant's own)",
    )
    return parser.parse_args()


async def _main() -> None:
    """Evaluate one collection against the golden set and write a JSON report.

    :raises SetupError: If the golden set is empty, or the collection has no
        assistant_collections registry row (_evaluate, _require_collection_versions).
    """
    args = _parse_args()
    repo_root = Path(__file__).resolve().parents[2]
    golden_set_path = (
        Path(args.golden_set)
        if args.golden_set
        else repo_root / "scripts" / "assistant" / "golden_set.jsonl"
    )
    entries = _load_golden_set(golden_set_path)
    title_to_path = _title_to_path(repo_root)
    settings = get_settings()
    config = _build_retrieval_config(args, settings)
    embeddings = make_embeddings(settings)
    reranker = (
        LlamaServerReranker(
            base_url=settings.assistant_rerank_base_url,
            model=settings.assistant_rerank_model,
            timeout=settings.assistant_llm_timeout_seconds,
        )
        if config.rerank
        else None
    )
    llm = make_chat_model(settings) if config.query_transform != "none" else None
    engine = make_engine(settings.assistant_vector_db_url)
    try:
        store = open_store(engine, table=args.collection, embeddings=embeddings)
        row = await _fetch_collection_row(settings.assistant_vector_db_url, args.collection)
        app_version, corpus_version = _require_collection_versions(row, args.collection)
        retriever = DocsRetriever(
            store=store, config=_scoring_config(config), reranker=reranker, llm=llm
        )
        metrics = await _evaluate(entries, retriever, title_to_path)
    finally:
        await engine.close()

    report = _finalize_report(
        metrics,
        args.collection,
        app_version,
        corpus_version,
        config,
        settings.assistant_llm_model,
    )
    report["generated_at"] = datetime.now(UTC).isoformat()
    out_dir = repo_root / "supplementary" / "assistant-eval"
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / f"{args.collection}-{report['generated_at'].replace(':', '-')}.json"
    out_path.write_text(json.dumps(report, indent=2), encoding="utf-8")

    print(
        f"mode={report['mode']} query_transform={report['query_transform']} "
        f"k={report['k']} candidates={report['candidates']} "
        f"word_weight={report['word_weight']} rerank={report['rerank']}"
    )
    print(
        f"hit@1={report['hit_at_1']:.2f} hit@3={report['hit_at_3']:.2f} "
        f"hit@5={report['hit_at_5']:.2f} MRR={report['mrr']:.2f} nDCG@5={report['ndcg_at_5']:.2f}"
    )
    print(f"Report written to {out_path}")


if __name__ == "__main__":
    install_process_hooks()
    asyncio.run(_main())
