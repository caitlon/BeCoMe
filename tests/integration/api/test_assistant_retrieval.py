"""Integration tests for retrieval.py against real PostgreSQL+pgvector."""

import pytest
from langchain_core.documents import Document

from api.assistant.rag.models import make_embeddings
from api.assistant.rag.retrieval import DocsRetriever, RetrievalConfig
from api.assistant.rag.store import create_collection, make_engine, open_store
from api.config import Settings
from tests.shared.assistant_fakes import verbatim_query_model
from tests.shared.embedding_server import EmbeddingHandler, serve
from tests.shared.pgvector import connection_url, needs_pgvector

pytestmark = [*needs_pgvector, pytest.mark.usefixtures("no_dotenv")]


@pytest.fixture
def fake_embedding_server():
    """Start a local HTTP server answering like a hosted embeddings endpoint."""
    with serve(EmbeddingHandler) as url:
        yield url


class TestDocsRetrieverAgainstRealPgvector:
    """Closes the loop on typing store as VectorStore (CONTRACT ISSUE 2, Task 124.16):
    PGVectorStore must stay a valid argument, not only InMemoryVectorStore in fakes-only
    unit tests."""

    @pytest.mark.asyncio
    async def test_searches_a_real_pgvector_backed_store(self, postgresql, fake_embedding_server):
        """
        GIVEN a PGVectorStore backed by a real pgvector table, with one document added
        WHEN DocsRetriever searches it
        THEN the document comes back as a RetrievedChunk with its metadata mapped
        """
        # GIVEN: the embeddings client comes from the same factory production code uses
        # (not a directly-constructed client class) so this file names no chat-model or
        # embeddings vendor class of its own.
        settings = Settings(
            secret_key="test-secret-key",
            assistant_embedding_base_url=fake_embedding_server,
            assistant_embedding_model="fake-embedding-model",
        )
        embeddings = make_embeddings(settings)
        engine = make_engine(connection_url(postgresql))
        try:
            await create_collection(engine, table="docs_test_retrieval", vector_size=8)
            store = open_store(engine, table="docs_test_retrieval", embeddings=embeddings)
            await store.aadd_documents(
                [
                    Document(
                        page_content="BeCoMe combines the mean and the median.",
                        metadata={
                            "title": "Method",
                            "heading_path": "Overview",
                            "url": "https://docs.becomify.app/method-description/",
                            "layer": "public",
                        },
                    )
                ]
            )
            config = RetrievalConfig(k=1)
            retriever = DocsRetriever(store=store, config=config, llm=verbatim_query_model())

            # WHEN
            results = await retriever.search("mean and median")

            # THEN
            assert len(results) == 1
            assert results[0].title == "Method"
            assert results[0].section == "Overview"
            assert results[0].url == "https://docs.becomify.app/method-description/"
        finally:
            await engine.close()

    @pytest.mark.asyncio
    async def test_scores_rank_the_exact_match_first_in_descending_order(
        self, postgresql, fake_embedding_server
    ):
        """
        GIVEN a PGVectorStore with one document matching the query exactly and one
              document with no textual relation to it
        WHEN DocsRetriever searches for the exact-match text, and runs the meaning
             ranking for it
        THEN the exact-match document comes back first from both, its meaning score is
             the higher of the two, and the meaning scores are in descending order -
             proving score means "higher is more relevant" against the real store, not
             the raw distance (lower is more relevant) that PGVectorStore's own
             similarity search returns underneath
        """
        # GIVEN: the embeddings client comes from the same factory production code uses,
        # same as test_searches_a_real_pgvector_backed_store above.
        query_text = "BeCoMe combines the mean and the median."
        settings = Settings(
            secret_key="test-secret-key",
            assistant_embedding_base_url=fake_embedding_server,
            assistant_embedding_model="fake-embedding-model",
        )
        embeddings = make_embeddings(settings)
        engine = make_engine(connection_url(postgresql))
        try:
            await create_collection(engine, table="docs_test_retrieval_ranking", vector_size=8)
            store = open_store(engine, table="docs_test_retrieval_ranking", embeddings=embeddings)
            await store.aadd_documents(
                [
                    Document(
                        page_content="Cats are small domesticated carnivorous mammals.",
                        metadata={
                            "title": "Unrelated",
                            "heading_path": "",
                            "url": None,
                            "layer": "public",
                        },
                    ),
                    Document(
                        page_content=query_text,
                        metadata={
                            "title": "Method",
                            "heading_path": "Overview",
                            "url": None,
                            "layer": "public",
                        },
                    ),
                ]
            )
            config = RetrievalConfig(k=2)
            retriever = DocsRetriever(store=store, config=config, llm=verbatim_query_model())

            # WHEN
            results = await retriever.search(query_text)
            ranking = await retriever._search_dense(query_text, 2)

            # THEN
            assert len(results) == 2
            assert results[0].title == "Method"
            merged = [chunk.score for chunk in results]
            assert merged == sorted(merged, reverse=True)
            assert len(ranking) == 2
            assert ranking[0][0].metadata["title"] == "Method"
            scores = [score for _, score in ranking]
            assert scores[0] == max(scores)
            assert scores == sorted(scores, reverse=True)
        finally:
            await engine.close()
