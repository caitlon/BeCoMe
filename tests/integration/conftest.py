"""Shared pytest fixtures for integration tests.

An answer of an app route that the OpenAPI document does not declare fails the test that got it
(``tests/api_answer_guard.py``).
"""

from collections.abc import Iterator
from pathlib import Path

import pytest

from src.calculators.become_calculator import BeCoMeCalculator
from tests import api_answer_guard

api_answer_guard.install()


@pytest.fixture(autouse=True)
def _every_answer_is_declared() -> Iterator[None]:
    """Fail a test whose client got an answer the OpenAPI document does not declare.

    What a unit test left behind before this one is dropped: the check is for this tier.

    :yield: Control to the test.
    """
    api_answer_guard.take_violations()
    yield
    if found := api_answer_guard.take_violations():
        pytest.fail("undeclared answer(s):\n" + "\n".join(found), pytrace=False)


@pytest.fixture(scope="class")
def calculator() -> BeCoMeCalculator:
    """
    BeCoMeCalculator instance for tests.

    :return: BeCoMeCalculator instance
    """
    return BeCoMeCalculator()


@pytest.fixture(scope="session")
def example_data_dir() -> Path:
    """
    Path to example data directory.

    :return: Path to examples/data directory
    """
    return Path("examples/data")


@pytest.fixture
def budget_case_file(example_data_dir: Path) -> str:
    """
    Path to budget case text file.

    :param example_data_dir: Path to examples data directory
    :return: String path to budget_case.txt file
    """
    return str(example_data_dir / "budget_case.txt")


@pytest.fixture
def floods_case_file(example_data_dir: Path) -> str:
    """
    Path to floods case text file.

    :param example_data_dir: Path to examples data directory
    :return: String path to floods_case.txt file
    """
    return str(example_data_dir / "floods_case.txt")


@pytest.fixture
def pendlers_case_file(example_data_dir: Path) -> str:
    """
    Path to pendlers case text file.

    :param example_data_dir: Path to examples data directory
    :return: String path to pendlers_case.txt file
    """
    return str(example_data_dir / "pendlers_case.txt")
