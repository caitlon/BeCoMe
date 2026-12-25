"""Unit tests for the Czech interface words given to the query translation."""

import json
from pathlib import Path
from typing import Any

import pytest
from langchain_core.embeddings import DeterministicFakeEmbedding
from langchain_core.language_models import FakeListChatModel
from langchain_core.vectorstores import InMemoryVectorStore

from api.assistant.rag.interface_words import INTERFACE_WORDS, InterfaceWord, interface_words_in
from api.assistant.rag.retrieval import DocsRetriever, RetrievalConfig

_LOCALES = Path(__file__).parents[5] / "frontend" / "src" / "i18n" / "locales"


def _text(language: str, key: str) -> Any:
    """Read one value of the interface's texts, by "<locale file>:<path of keys>"."""
    name, path = key.split(":")
    node: Any = json.loads((_LOCALES / language / f"{name}.json").read_text(encoding="utf-8"))
    for part in path.split("."):
        node = node[part]
    return node


class _PromptRecorder(FakeListChatModel):
    """A fake model that remembers the last prompt it got."""

    prompt: str = ""

    def _call(self, messages, *args, **kwargs) -> str:
        self.prompt = str(messages[-1].content)
        return super()._call(messages, *args, **kwargs)


async def _translation_prompt(question: str) -> str:
    """Return the prompt the search sends to the model for a question."""
    llm = _PromptRecorder(responses=["translated"])
    store = InMemoryVectorStore(DeterministicFakeEmbedding(size=16))
    config = RetrievalConfig(mode="dense", query_transform="translate_en")
    retriever = DocsRetriever(store=store, config=config, reranker=None, llm=llm)
    assert await retriever._transformed_queries(question) == ["translated"]
    return llm.prompt


class TestInterfaceWords:
    """The list agrees with the interface and picks only the questions that mean a label."""

    @pytest.mark.parametrize("word", INTERFACE_WORDS, ids=lambda word: word.english)
    def test_each_word_is_the_label_the_interface_shows(self, word: InterfaceWord):
        """
        GIVEN a listed word
        WHEN its key is read in both locales
        THEN the interface shows exactly these two labels
        """
        assert _text("cs", word.key) == word.czech
        assert _text("en", word.key) == word.english

    @pytest.mark.parametrize(
        ("question", "english"),
        [
            ("Co znamená úroveň spolehlivosti?", ["Confidence"]),
            ("co znamena uroven spolehlivosti", ["Confidence"]),
            ("Co znamená vysoká spolehlivost u výsledku?", ["Confidence"]),
            ("Je střední spolehlivost dobrá?", ["Confidence", "Moderate Confidence"]),
            ("Proč je spolehlivost Střední?", ["Confidence", "Moderate Confidence"]),
            ("Co znamená verdikt shody?", ["Agreement verdict"]),
            ("Je panel ve shodě?", ["Agreement verdict"]),
            ("Co ukazuje graf Rozložení?", ["Landscape"]),
            ("Co je na záložce \u201eRozložení\u201c?", ["Landscape"]),
            ("Co jsou pomocné výpočty?", ["Supporting calculations"]),
            ("Co je pomocný výpočet?", ["Supporting calculations"]),
            ("K čemu je ukázkový projekt?", ["Example"]),
            ("Co je v ukázce?", ["Example"]),
            ("Kolik ukázek mám?", ["Example"]),
        ],
    )
    def test_a_question_with_a_label_finds_it_in_any_case_ending(
        self, question: str, english: list[str]
    ):
        """
        GIVEN a question with a label in some case ending, with or without diacritics
        WHEN its interface words are listed
        THEN the label is among them
        """
        assert [word.english for word in interface_words_in(question)] == english

    @pytest.mark.parametrize(
        "question",
        [
            "Jaká je střední hodnota názorů?",
            "Jaké je rozložení názorů?",
            "Jaké suroviny střední firma kupuje?",
            "Jak je zajištěna spolehlivost aplikace?",
            "Proč je v panelu neshoda?",
            "Proč se experti shodli shodou okolností?",
            "Jak pozvu experty?",
        ],
    )
    def test_the_same_word_in_another_sense_is_left_alone(self, question: str):
        """
        GIVEN a question that uses such a word in its ordinary sense, or none at all
        WHEN its interface words are listed
        THEN there are none
        """
        assert interface_words_in(question) == []


class TestTranslationWithInterfaceWords:
    """The search hands the names of the interface to the translator."""

    @pytest.mark.asyncio
    async def test_the_suggested_question_on_confidence_carries_its_english_name(self):
        """
        GIVEN the Czech questions the panel suggests in a project
        WHEN the one on the confidence level is translated for the search
        THEN the prompt names the badge in English and ends with the question itself
        """
        # GIVEN
        label = _text("cs", "projects:detail.confidence")[:-1].lower()
        [question] = [
            text for text in _text("cs", "assistant:empty.suggestionsProject") if label in text
        ]

        # WHEN
        prompt = await _translation_prompt(question)

        # THEN
        assert '"Spolehlivost" is "Confidence"' in prompt
        assert prompt.endswith(f"\n\n{question}")

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("question", "start"),
        [
            pytest.param(
                "Je chyba malá proto, že se experti shodují?",
                "Translate the following Czech text to English. ",
                id="czech",
            ),
            pytest.param(
                "Jak pozvu experty?",
                "Translate the following text to English. ",
                id="too-short-to-tell",
            ),
            pytest.param(
                "Wie lade ich Experten ein?",
                "Translate the following text to English. ",
                id="german",
            ),
        ],
    )
    async def test_a_question_without_such_a_word_gets_the_plain_request(self, question, start):
        """
        GIVEN a question with no word of the list
        WHEN it is translated for the search
        THEN the prompt is the plain request, speaks of no interface, and names Czech only for
             a question recognised as Czech
        """
        prompt = await _translation_prompt(question)

        assert prompt == f"{start}Reply with only the translation:\n\n{question}"
