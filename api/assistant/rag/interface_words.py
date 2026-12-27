"""Czech words of the interface that a plain translation turns into another English word.

The Czech interface shows "Spolehlivost" where the English one shows "Confidence", and a
translator that does not know the interface writes "reliability". The documents use the English
interface's names, so a search with the plain translation finds other pages. The words listed here
go to the translator together with their English names.

The labels are copies of the locale files, which the deployed API does not have. A unit test
compares each one with its key in both languages, so a renamed label fails the test.
"""

import re
from dataclasses import dataclass

from api.utils.diacritics import strip_diacritics


@dataclass(frozen=True)
class InterfaceWord:
    """One label of the interface in both languages.

    :param key: Where the label stands: ``"<locale file>:<path of keys>"``. A path to a group of
        labels means the word that each of them ends with, a path to a sentence the label that
        stands in it.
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
    # The reliability of an application or a server keeps its plain translation.
    InterfaceWord(
        "projects:detail.confidenceLevel",
        "Spolehlivost",
        "Confidence",
        r"spolehlivost\w*\b(?! (?:aplikac|server|softwar|system|databaz|sluz|zaloh))",
    ),
    # "Stredni hodnota" is a mean and "rozlozeni nazoru" a distribution, so these two words count
    # only beside the ones that make them labels.
    InterfaceWord(
        "projects:detail.confidenceLevel.moderate",
        "Střední spolehlivost",
        "Moderate Confidence",
        r"stredni\w* (?:urov|spolehlivost|shod)|(?:urov|spolehlivost)\w* stredni",
    ),
    InterfaceWord(
        "projects:detail.agreementScale.closest",
        "Škála souhlasu",
        "Agreement scale",
        r"skal\w* souhlasu",
    ),
    InterfaceWord(
        "projects:detail.vizTab.landscape",
        "Rozložení",
        "Landscape",
        r"(?:graf|zobrazeni|pohled|zaloz(?:k|c|ek))\w* \W?rozlozeni",
    ),
    InterfaceWord(
        "projects:detail.supportingCalcs",
        "Pomocné výpočty",
        "Supporting calculations",
        r"pomocn\w+ vypoc(?:t|et)",
    ),
    InterfaceWord("projects:card.exampleBadge", "Ukázka", "Example", r"ukaz(?:k|c|ek)"),
)


def interface_words_in(question: str) -> list[InterfaceWord]:
    """List the interface's words that a question uses, in any case ending, typed with or
    without diacritics.

    :param question: The user's question.
    :return: The words found, in the order of :data:`INTERFACE_WORDS`.
    """
    plain = strip_diacritics(question.lower())
    return [word for word in INTERFACE_WORDS if re.search(rf"\b(?:{word.stem})", plain)]
