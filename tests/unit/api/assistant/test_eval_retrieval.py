"""Unit tests for the retrieval eval's metrics (fakes only, no network)."""

import argparse
import dataclasses
import json
from unittest.mock import AsyncMock, MagicMock

import pytest
from langchain_core.embeddings import DeterministicFakeEmbedding
from langchain_core.vectorstores import InMemoryVectorStore

from api.assistant.rag.retrieval import DocsRetriever, RetrievalConfig, RetrievedChunk
from api.config import Settings
from tests.shared.assistant_fakes import stub_rankings
from tests.shared.git_repo import track_files
from tests.shared.scripts import load_script

ev = load_script("scripts/assistant/eval_retrieval.py")


def _chunk(title: str) -> RetrievedChunk:
    """A RetrievedChunk with only the field the metrics care about (title)."""
    return RetrievedChunk(
        text="x", title=title, section="", url=None, layer="public", score=1.0, chunk_text="x"
    )


class TestNdcgAt5:
    """nDCG@5 with binary relevance, verified against hand-computed values."""

    def test_all_gold_sources_at_the_top_is_perfect(self):
        """
        GIVEN five gold sources, each retrieved at its own rank 1-5
        WHEN nDCG@5 scores them
        THEN it is exactly 1.0
        """
        assert ev._ndcg_at_5([1, 1, 1, 1, 1], 5) == 1.0

    def test_none_relevant_is_zero(self):
        """
        GIVEN no relevant results
        WHEN nDCG@5 scores them
        THEN it is exactly 0.0
        """
        assert ev._ndcg_at_5([0, 0, 0, 0, 0], 2) == 0.0

    def test_no_gold_sources_is_zero(self):
        """
        GIVEN a query with no gold sources
        WHEN nDCG@5 scores it
        THEN it is exactly 0.0 (avoids dividing by zero)
        """
        assert ev._ndcg_at_5([0, 0, 0, 0, 0], 0) == 0.0

    def test_single_gold_source_at_the_top_is_perfect(self):
        """
        GIVEN the only gold source retrieved at rank 1
        WHEN nDCG@5 scores it
        THEN it is exactly 1.0 - rank 1 is where a single hit belongs
        """
        assert ev._ndcg_at_5([1, 0, 0, 0, 0], 1) == 1.0

    def test_hits_out_of_ideal_order_score_between_zero_and_one(self):
        """
        GIVEN two gold sources retrieved at ranks 2 and 4
        WHEN nDCG@5 scores them
        THEN it matches the hand-computed (1/log2(3) + 1/log2(5)) / (1 + 1/log2(3))
        """
        assert round(ev._ndcg_at_5([0, 1, 0, 1, 0], 2), 4) == 0.6509

    def test_ideal_is_capped_at_five_results(self):
        """
        GIVEN seven gold sources and five of them retrieved at ranks 1-5
        WHEN nDCG@5 scores them
        THEN it is 1.0, because only five results fit in the top five
        """
        assert ev._ndcg_at_5([1, 1, 1, 1, 1], 7) == 1.0


class TestEvaluateQuery:
    """_evaluate_query turns one query's retrieved chunks into its metrics row."""

    def test_scores_a_query_whose_only_gold_source_is_the_top_result(self):
        """
        GIVEN a query whose top-ranked chunk is the gold source
        WHEN _evaluate_query scores it
        THEN hit@1/3/5 are all True, reciprocal_rank is 1.0, and nDCG@5 is 1.0
        """
        # GIVEN
        title_to_path = {"Reading the result": "docs/user/reading-the-result.md"}
        chunks = [_chunk("Reading the result"), _chunk("Getting started")]
        gold_paths = frozenset({"docs/user/reading-the-result.md"})

        # WHEN
        row = ev._evaluate_query(chunks, gold_paths, title_to_path)

        # THEN
        assert row["hit_at_1"] is True
        assert row["hit_at_3"] is True
        assert row["hit_at_5"] is True
        assert row["reciprocal_rank"] == 1.0
        assert row["ndcg_at_5"] == 1.0

    def test_scores_a_query_with_no_gold_source_retrieved(self):
        """
        GIVEN a query whose retrieved chunks never match its gold sources
        WHEN _evaluate_query scores it
        THEN every metric for that query is its zero value
        """
        # GIVEN
        title_to_path = {"Getting started": "docs/user/getting-started.md"}
        chunks = [_chunk("Getting started")]
        gold_paths = frozenset({"docs/user/reading-the-result.md"})

        # WHEN
        row = ev._evaluate_query(chunks, gold_paths, title_to_path)

        # THEN
        assert row["hit_at_1"] is False
        assert row["hit_at_3"] is False
        assert row["hit_at_5"] is False
        assert row["reciprocal_rank"] == 0.0
        assert row["ndcg_at_5"] == 0.0

    def test_one_of_two_gold_sources_at_rank_one_is_not_perfect(self):
        """
        GIVEN a query with two gold sources of which only one is retrieved, at rank 1
        WHEN _evaluate_query scores it
        THEN nDCG@5 is 1 / (1 + 1/log2(3)) = 0.6131, not 1.0
        """
        # GIVEN
        title_to_path = {"A": "docs/a.md", "B": "docs/b.md", "Other": "docs/other.md"}
        chunks = [_chunk("A"), _chunk("Other")]
        gold_paths = frozenset({"docs/a.md", "docs/b.md"})

        # WHEN
        row = ev._evaluate_query(chunks, gold_paths, title_to_path)

        # THEN
        assert round(row["ndcg_at_5"], 4) == 0.6131

    def test_repeated_chunks_of_one_gold_source_are_credited_once(self):
        """
        GIVEN three gold sources and five retrieved chunks that all come from one of them
        WHEN _evaluate_query scores it
        THEN nDCG@5 is 1 / (1 + 1/log2(3) + 1/log2(4)) = 0.4693, and hit@k and
            reciprocal_rank are unchanged by the deduplication
        """
        # GIVEN
        title_to_path = {
            "A": "docs/a.md",
            "B": "docs/b.md",
            "C": "docs/c.md",
        }
        chunks = [_chunk("A")] * 5
        gold_paths = frozenset({"docs/a.md", "docs/b.md", "docs/c.md"})

        # WHEN
        row = ev._evaluate_query(chunks, gold_paths, title_to_path)

        # THEN
        assert round(row["ndcg_at_5"], 4) == 0.4693
        assert row["hit_at_1"] is True
        assert row["hit_at_3"] is True
        assert row["hit_at_5"] is True
        assert row["reciprocal_rank"] == 1.0

    def test_two_titles_of_one_gold_source_are_credited_once(self):
        """
        GIVEN two gold sources and two chunks with different titles that map to the
            same gold path, followed by three chunks from a non-gold path
        WHEN _evaluate_query scores it
        THEN only the first chunk counts: nDCG@5 is 1 / (1 + 1/log2(3)) = 0.6131,
            hit@1 is True and reciprocal_rank is 1.0
        """
        # GIVEN
        title_to_path = {"A1": "docs/a.md", "A2": "docs/a.md", "X": "docs/x.md"}
        chunks = [_chunk("A1"), _chunk("A2"), _chunk("X"), _chunk("X"), _chunk("X")]
        gold_paths = frozenset({"docs/a.md", "docs/b.md"})

        # WHEN
        row = ev._evaluate_query(chunks, gold_paths, title_to_path)

        # THEN
        assert round(row["ndcg_at_5"], 4) == 0.6131
        assert row["hit_at_1"] is True
        assert row["reciprocal_rank"] == 1.0

    def test_a_gold_source_below_rank_five_does_not_count(self):
        """
        GIVEN one gold source retrieved only at rank 6, after five non-gold chunks
        WHEN _evaluate_query scores it
        THEN nDCG@5 is 0.0 and hit@5 is False
        """
        # GIVEN
        title_to_path = {f"X{i}": f"docs/x{i}.md" for i in range(5)} | {"A": "docs/a.md"}
        chunks = [_chunk(f"X{i}") for i in range(5)] + [_chunk("A")]
        gold_paths = frozenset({"docs/a.md"})

        # WHEN
        row = ev._evaluate_query(chunks, gold_paths, title_to_path)

        # THEN
        assert row["ndcg_at_5"] == 0.0
        assert row["hit_at_5"] is False

    def test_a_second_gold_source_never_lowers_the_score(self):
        """
        GIVEN two gold sources, one run retrieving only A at rank 1 and another
            retrieving A at rank 1 and B at rank 3
        WHEN _evaluate_query scores both
        THEN the run that also finds B scores (1 + 1/log2(4)) / (1 + 1/log2(3)) = 0.9197,
            above the single-hit run at 0.6131
        """
        # GIVEN
        title_to_path = {"A": "docs/a.md", "B": "docs/b.md", "Other": "docs/other.md"}
        gold_paths = frozenset({"docs/a.md", "docs/b.md"})
        single = [_chunk("A"), _chunk("Other"), _chunk("Other")]
        both = [_chunk("A"), _chunk("Other"), _chunk("B")]

        # WHEN
        single_row = ev._evaluate_query(single, gold_paths, title_to_path)
        both_row = ev._evaluate_query(both, gold_paths, title_to_path)

        # THEN
        assert round(single_row["ndcg_at_5"], 4) == 0.6131
        assert round(both_row["ndcg_at_5"], 4) == 0.9197
        assert both_row["ndcg_at_5"] > single_row["ndcg_at_5"]


class TestTitleToPath:
    """_title_to_path resolves a chunk's title back to the repo-relative path it came from."""

    def test_raises_on_a_duplicate_title_across_two_public_sources(self, tmp_path):
        """
        GIVEN two public markdown files under docs/ that share the same H1 title
        WHEN _title_to_path builds its title -> path mapping
        THEN it raises ValueError naming both files, rather than silently
             letting the second source's path overwrite the first's
        """
        # GIVEN
        docs_dir = tmp_path / "docs"
        docs_dir.mkdir()
        (docs_dir / "one.md").write_text("# Same Title\n\nFirst file.\n", encoding="utf-8")
        (docs_dir / "two.md").write_text("# Same Title\n\nSecond file.\n", encoding="utf-8")
        track_files(tmp_path)

        # WHEN / THEN
        with pytest.raises(ValueError, match=r"share a title \(docs/.+\.md and docs/.+\.md\)"):
            ev._title_to_path(tmp_path)


class TestEvaluateGuardsEmptyGoldenSet:
    """_evaluate refuses an empty golden set instead of dividing by zero."""

    @pytest.mark.asyncio
    async def test_raises_on_an_empty_golden_set(self):
        """
        GIVEN no golden-set entries
        WHEN _evaluate runs
        THEN it raises ValueError instead of dividing the per-query totals by zero
        """
        with pytest.raises(ValueError, match="empty"):
            await ev._evaluate([], None, {})


class TestRequireCollectionVersions:
    """_require_collection_versions turns a missing registry row into a clear failure."""

    def test_returns_the_row_when_one_exists(self):
        """
        GIVEN a registry row for the collection
        WHEN _require_collection_versions checks it
        THEN it returns the row unchanged
        """
        assert ev._require_collection_versions(("v1", "wave-1"), "docs_default") == (
            "v1",
            "wave-1",
        )

    def test_raises_a_clear_error_when_the_collection_has_no_registry_row(self):
        """
        GIVEN no registry row for the collection (row is None)
        WHEN _require_collection_versions checks it
        THEN it raises ValueError naming the collection, so a report is never written
             without a way to trace what corpus and app version produced it
        """
        with pytest.raises(ValueError, match="docs_default"):
            ev._require_collection_versions(None, "docs_default")


class TestFinalizeReport:
    """_finalize_report attaches the collection, its versions, and the retrieval settings."""

    def test_attaches_collection_name_and_versions(self):
        """
        GIVEN aggregated metrics, a collection name, its registry versions, and the
             retrieval config that produced them
        WHEN _finalize_report merges them
        THEN the result carries the metrics plus collection/app_version/corpus_version
        """
        # GIVEN
        metrics = {"per_query": [], "hit_at_1": 1.0, "mrr": 1.0, "ndcg_at_5": 1.0}
        config = RetrievalConfig(mode="dense", k=5, rerank=False, query_transform="none")

        # WHEN
        report = ev._finalize_report(
            metrics, "docs_default", "v1.2.3", "wave-1-dirty", config, "query-model"
        )

        # THEN
        assert report["collection"] == "docs_default"
        assert report["app_version"] == "v1.2.3"
        assert report["corpus_version"] == "wave-1-dirty"
        assert report["hit_at_1"] == 1.0

    def test_keeps_a_none_corpus_version_as_none(self):
        """
        GIVEN a registry row where corpus_version is None (its corpus dir is not a git repo)
        WHEN _finalize_report merges it
        THEN corpus_version stays None in the report rather than being coerced
        """
        config = RetrievalConfig(mode="dense", k=5, rerank=False, query_transform="none")
        report = ev._finalize_report({}, "docs_default", "v1.2.3", None, config, "query-model")
        assert report["corpus_version"] is None

    def test_records_the_retrieval_settings_next_to_the_versions(self):
        """
        GIVEN a retrieval config with a non-default mode, rerank, query_transform, and k
        WHEN _finalize_report merges it into the report
        THEN the report carries them, the candidates and the query model, so two reports of the same
             collection measured under different settings can be told apart
        """
        config = RetrievalConfig(
            mode="bm25", k=3, rerank=True, query_transform="hyde", word_weight=2.0
        )

        report = ev._finalize_report({}, "docs_default", "v1.2.3", "wave-1", config, "query-model")

        assert report["mode"] == "bm25"
        assert report["rerank"] is True
        assert report["query_transform"] == "hyde"
        assert report["k"] == 3
        assert report["candidates"] == 12
        assert report["word_weight"] == 2.0
        assert report["query_model"] == "query-model"

    def test_records_no_query_model_when_the_query_is_not_transformed(self):
        """
        GIVEN a config that searches the query as it is, with 7 candidates
        WHEN _finalize_report merges it
        THEN query_model is None and candidates is 7
        """
        config = RetrievalConfig(k=3, candidates=7, query_transform="none")

        report = ev._finalize_report({}, "docs_default", "v1", "c1", config, "query-model")

        assert report["query_model"] is None
        assert report["candidates"] == 7


def _assistant_settings(monkeypatch, tmp_path) -> Settings:
    """Settings asking for 7 passages, read away from the repository's .env."""
    monkeypatch.chdir(tmp_path)
    return Settings(
        secret_key="test-secret-key",  # pragma: allowlist secret
        assistant_retrieval_k=7,
    )


def _parsed(monkeypatch, *flags: str) -> argparse.Namespace:
    """The script's arguments as its parser reads this command line."""
    monkeypatch.setattr("sys.argv", ["eval_retrieval.py", "--collection", "docs_x", *flags])
    return ev._parse_args()


class TestBuildRetrievalConfig:
    """_build_retrieval_config starts from the assistant's config and applies the flags."""

    def test_no_flag_gives_the_assistant_s_own_config(self, monkeypatch, tmp_path):
        """
        GIVEN a command line with no retrieval flag
        WHEN the config is built
        THEN it is the one the assistant searches with, k taken from the settings
        """
        settings = _assistant_settings(monkeypatch, tmp_path)

        config = ev._build_retrieval_config(_parsed(monkeypatch), settings)

        assert config == RetrievalConfig(k=7)

    @pytest.mark.parametrize(
        ("flags", "field", "value"),
        [
            (["--mode", "bm25"], "mode", "bm25"),
            (["--query-transform", "none"], "query_transform", "none"),
            (["--k", "2"], "k", 2),
            (["--rerank"], "rerank", True),
            (["--no-rerank"], "rerank", False),
            (["--candidates", "9"], "candidates", 9),
            (["--word-weight", "2.5"], "word_weight", 2.5),
        ],
    )
    def test_a_flag_replaces_only_its_own_field(self, monkeypatch, tmp_path, flags, field, value):
        """
        GIVEN an assistant config that differs from the defaults, and one flag
        WHEN the config is built
        THEN the flag's field takes its value and every other field stays as the assistant's
        """
        settings = _assistant_settings(monkeypatch, tmp_path)
        own = RetrievalConfig(k=7, rerank=field == "rerank" and not value, candidates=4)
        monkeypatch.setattr(ev, "retrieval_config", lambda _settings: own)

        config = ev._build_retrieval_config(_parsed(monkeypatch, *flags), settings)

        assert config == dataclasses.replace(own, **{field: value})

    @pytest.mark.parametrize(
        ("flags", "candidates"),
        [(["--k", "20"], 20), (["--k", "2"], 12), (["--k", "20", "--candidates", "9"], 9)],
    )
    def test_the_candidates_follow_a_given_k_as_they_follow_the_setting(
        self, monkeypatch, tmp_path, flags, candidates
    ):
        """
        GIVEN the assistant's settings and a --k flag, with or without --candidates
        WHEN the config is built
        THEN its candidates are those of an assistant with that k, unless a flag names them
        """
        settings = _assistant_settings(monkeypatch, tmp_path)

        config = ev._build_retrieval_config(_parsed(monkeypatch, *flags), settings)

        assert config.candidates == candidates


class TestScoringConfig:
    """_scoring_config searches far enough for hit@5 without changing what comes first."""

    @pytest.mark.parametrize(
        ("measured", "searched"),
        [
            (RetrievalConfig(k=3), RetrievalConfig(k=5)),
            (RetrievalConfig(k=8), RetrievalConfig(k=8)),
            (
                RetrievalConfig(k=3, candidates=3, word_weight=1.0),
                RetrievalConfig(k=5, candidates=3, word_weight=1.0),
            ),
        ],
    )
    def test_asks_for_five_at_least_and_keeps_the_rest(self, measured, searched):
        """
        GIVEN a measured config
        WHEN the config to search with is made
        THEN it asks for at least five passages and every other field is the measured one
        """
        assert ev._scoring_config(measured) == searched

    @pytest.mark.asyncio
    async def test_its_search_starts_with_what_the_assistant_gets(self, monkeypatch):
        """
        GIVEN rankings in which five candidates each would give another first three
        WHEN a config with three candidates and its scoring config both search
        THEN the scored list is longer and starts with the measured one
        """
        measured = RetrievalConfig(k=3, candidates=3, query_transform="none")
        results = []
        for config in (measured, ev._scoring_config(measured)):
            retriever = DocsRetriever(
                store=InMemoryVectorStore(DeterministicFakeEmbedding(size=16)),
                config=config,
                reranker=None,
                llm=None,
            )
            stub_rankings(monkeypatch, retriever, {"q": "ABCDE"}, {"q": "FGEDH"})
            results.append([chunk.title for chunk in await retriever.search("q")])

        assert results == [["F", "G", "A"], ["F", "G", "A", "E", "B"]]


class TestMain:
    """_main searches with the scoring config and reports the measured one."""

    @pytest.mark.asyncio
    async def test_searches_for_five_and_reports_the_assistant_s_search(
        self, monkeypatch, tmp_path, capsys
    ):
        """
        GIVEN no flag beyond --collection, and every backend stubbed
        WHEN _main runs
        THEN the retriever asks for five passages with the default candidates and weight, and
             the report and the printed line name the assistant's search
        """
        # GIVEN
        golden_set = tmp_path / "scripts" / "assistant" / "golden_set.jsonl"
        golden_set.parent.mkdir(parents=True)
        golden_set.write_text("{}\n", encoding="utf-8")
        monkeypatch.setattr(ev, "__file__", str(golden_set.with_name("eval_retrieval.py")))
        monkeypatch.chdir(tmp_path)
        settings = Settings(
            secret_key="test-secret-key",  # pragma: allowlist secret
            assistant_retrieval_k=3,
        )
        metrics = dict.fromkeys(["hit_at_1", "hit_at_3", "hit_at_5", "mrr", "ndcg_at_5"], 1.0)
        retriever_class = MagicMock()
        for name, stand_in in {
            "get_settings": MagicMock(return_value=settings),
            "make_engine": MagicMock(return_value=MagicMock(close=AsyncMock())),
            "open_store": MagicMock(),
            "make_embeddings": MagicMock(),
            "make_chat_model": MagicMock(),
            "DocsRetriever": retriever_class,
            "_title_to_path": MagicMock(return_value={}),
            "_fetch_collection_row": AsyncMock(return_value=("v1", "c1")),
            "_evaluate": AsyncMock(return_value=metrics),
        }.items():
            monkeypatch.setattr(ev, name, stand_in)
        _parsed(monkeypatch)

        # WHEN
        await ev._main()

        # THEN
        searched = retriever_class.call_args.kwargs["config"]
        assert (searched.k, searched.candidates, searched.word_weight) == (5, 12, 1.25)
        [written] = (tmp_path / "supplementary" / "assistant-eval").iterdir()
        report = json.loads(written.read_text(encoding="utf-8"))
        assert (report["k"], report["candidates"], report["word_weight"]) == (3, 12, 1.25)
        assert "candidates=12 word_weight=1.25" in capsys.readouterr().out
        assert (report["mode"], report["query_transform"]) == ("hybrid", "translate_en")


class TestWordWeightFlag:
    """--word-weight accepts only a finite number above zero."""

    @pytest.mark.parametrize("text", ["0", "-1", "nan", "inf", "heavy"])
    def test_refuses_anything_else(self, monkeypatch, capsys, text):
        """
        GIVEN zero, a negative number, not-a-number, infinity, or a word
        WHEN the command line is parsed
        THEN argparse stops with a usage error that names the flag
        """
        with pytest.raises(SystemExit):
            _parsed(monkeypatch, "--word-weight", text)

        assert "--word-weight" in capsys.readouterr().err


class TestPositiveInt:
    """--k accepts only a whole number of at least one."""

    def test_accepts_a_positive_whole_number(self):
        """
        GIVEN the text "3"
        WHEN _positive_int parses it
        THEN it returns the integer 3
        """
        assert ev._positive_int("3") == 3

    @pytest.mark.parametrize("text", ["0", "-1", "2.5", "five"])
    def test_rejects_anything_else(self, text):
        """
        GIVEN zero, a negative number, a fraction, or a word
        WHEN _positive_int parses it
        THEN it raises ArgumentTypeError, so argparse stops with a usage error instead of
             writing a report in which k=0 made every query look like a miss
        """
        with pytest.raises(argparse.ArgumentTypeError):
            ev._positive_int(text)
