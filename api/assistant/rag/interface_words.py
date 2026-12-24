"""Czech words of the interface that a plain translation turns into another English word.

The Czech interface shows "Spolehlivost" where the English one shows "Confidence", and a
translator that does not know the interface writes "reliability". The documents use the English
interface's names, so a search with the plain translation finds other pages. The words listed here
go to the translator together with their English names.

The labels are copies of the locale files, which the deployed API does not have. A unit test
compares each one with its key in both languages, so a renamed label fails the test.
"""

import re
import unicodedata
from dataclasses import dataclass


@dataclass(frozen=True)
class InterfaceWord:
    """One label of the interface in both languages.

    :param key: Where the label stands: ``"<locale file>:<path of keys>"``.
    :param czech: The Czech label.
    :param english: The English label.
    :param stem: What a question must hold for the label to be meant, as a pattern on
        lowercase text without diacritics: the start of the Czech word in any case ending.
    """

    key: str
    czech: str
    english: str
    stem: str


INTERFACE_WORDS: tuple[InterfaceWord, ...] = (
    InterfaceWord("projects:detail.confidence", "Spolehlivost", "Confidence", r"spolehlivost"),
    # "Stredni hodnota" is a mean and "rozlozeni nazoru" a distribution, so these two words count
    # only beside the ones that make them labels.
    InterfaceWord(
        "projects:detail.confidenceLevel.moderate",
        "Střední",
        "Moderate",
        r"stredni\w* (?:urov|spolehlivost|shod)",
    ),
    InterfaceWord(
        "projects:detail.likertVerdict.title", "Verdikt shody", "Agreement verdict", r"shod"
    ),
    InterfaceWord(
        "projects:detail.vizTab.landscape",
        "Rozložení",
        "Landscape",
        r"(?:graf\w*|zobrazeni\w*|pohled\w*|zalozk\w*) rozlozeni",
    ),
    InterfaceWord(
        "projects:detail.supportingCalcs",
        "Pomocné výpočty",
        "Supporting calculations",
        r"pomocn\w+ vypoct",
    ),
    InterfaceWord("projects:card.exampleBadge", "Ukázka", "Example", r"ukazk"),
)


def _without_diacritics(text: str) -> str:
    """Lowercase a text and drop its diacritics, so "spolehlivosti" typed either way matches."""
    decomposed = unicodedata.normalize("NFKD", text.lower())
    return "".join(char for char in decomposed if not unicodedata.combining(char))


def interface_words_in(question: str) -> list[InterfaceWord]:
    """List the interface's words that a question uses, in any case ending.

    :param question: The user's question.
    :return: The words found, in the order of :data:`INTERFACE_WORDS`.
    """
    plain = _without_diacritics(question)
    return [word for word in INTERFACE_WORDS if re.search(rf"\b{word.stem}", plain)]
