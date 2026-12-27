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

# Labels that the interface shows only inside a sentence.
_IN_A_SENTENCE = {"projects:detail.agreementScale.closest"}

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
    retriever = DocsRetriever(store=store, config=RetrievalConfig(), llm=llm)
    assert await retriever._search_query(question) == "translated"
    return llm.prompt


class TestInterfaceWords:
    """The list agrees with the interface and picks only the questions that mean a label."""

    @pytest.mark.parametrize("word", INTERFACE_WORDS, ids=lambda word: word.english)
    def test_each_word_is_the_label_the_interface_shows(self, word: InterfaceWord):
        """
        GIVEN a listed word
        WHEN its key is read in both locales
        THEN the interface shows exactly these two labels, or every label of a group ends with
            them, or the sentence holds them
        """
        if word.key in _IN_A_SENTENCE:
            assert word in interface_words_in(_text("cs", word.key))
            assert word.english.lower() in _text("en", word.key).lower()
            return
        for language, listed in (("cs", word.czech), ("en", word.english)):
            shown = _text(language, word.key)
            if isinstance(shown, dict):
                assert {label.split()[-1].capitalize() for label in shown.values()} == {listed}
            else:
                assert shown == listed

    @pytest.mark.parametrize(
        ("question", "english"),
        [
            ("Co znamená úroveň spolehlivosti?", ["Confidence"]),
            ("co znamena uroven spolehlivosti", ["Confidence"]),
            ("Co znamená vysoká spolehlivost u výsledku?", ["Confidence"]),
            ("Proč je nízká spolehlivost?", ["Confidence"]),
            ("Je střední spolehlivost dobrá?", ["Confidence", "Moderate Confidence"]),
            ("Proč je spolehlivost Střední?", ["Confidence", "Moderate Confidence"]),
            ("Co je škála souhlasu?", ["Agreement scale"]),
            ("Jak ctu vysledek na skale souhlasu?", ["Agreement scale"]),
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
            "Je panel ve shodě?",
            "Jakou škálu zvolit, když experti nesouhlasí?",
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
        badge = _text("cs", "projects:detail.confidenceLevel.high")
        label = badge.split()[-1][:-1].lower()
        [question] = [
            text for text in _text("cs", "assistant:empty.suggestionsProject") if label in text
        ]

        # WHEN
        prompt = await _translation_prompt(question)

        # THEN
        assert prompt.startswith("Translate the following Czech text to English. ")
        assert '"Spolehlivost" is "Confidence"' in prompt
        assert prompt.endswith(f"\n\n{question}")

    @pytest.mark.asyncio
    async def test_a_question_without_such_a_word_gets_the_plain_request(self):
        """
        GIVEN a Czech question with no word of the list, too short to tell its language
        WHEN it is translated for the search
        THEN the prompt is the plain request, names Czech and speaks of no interface
        """
        prompt = await _translation_prompt("Je chyba malá?")

        assert prompt == (
            "Translate the following Czech text to English. "
            "Reply with only the translation:\n\nJe chyba malá?"
        )
