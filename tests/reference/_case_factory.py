"""Factory function for creating reference case dictionaries."""

from pathlib import Path

from examples.utils.data_loading import load_data_from_txt


def create_case(case_name: str, expected_result: dict) -> dict:
    """Combine a case's opinions from examples/data/ with its expected results.

    :param case_name: Name of the case, e.g. "Budget"
    :param expected_result: Expected calculation results from Excel
    :return: Dictionary with the keys opinions and expected_result
    :raises FileNotFoundError: If the data file does not exist
    :raises ValueError: If the data file format is invalid
    """
    data_dir = Path(__file__).parent.parent.parent / "examples" / "data"
    opinions, _ = load_data_from_txt(str(data_dir / f"{case_name.lower()}_case.txt"))

    return {
        "opinions": opinions,
        "expected_result": expected_result,
    }
