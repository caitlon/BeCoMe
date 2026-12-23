"""Read a project's compromise as a confidence level.

The rule is :func:`~src.interpreters.agreement_level.interpret_agreement`; this module takes
the width of the scale off the project. The level follows :mod:`api.services.likert_verdict`:
computed on every read and never stored, because a value computed from stored data and written
back is a cache without invalidation. The result page and the PDF export both read it here, so
they cannot show different levels.
"""

from api.db.models import Project
from src.interpreters.agreement_level import AgreementLevel, interpret_agreement


def derive_agreement(project: Project, max_error: float) -> AgreementLevel:
    """Read a compromise's max error as a level for that project's scale.

    :param project: Project the compromise belongs to, for its scale bounds.
    :param max_error: Max error of the compromise, in the units of that scale.
    :return: The level the interface labels this error with.
    :raises ValueError: If max error is negative, or the scale has no width.
    """
    return interpret_agreement(max_error, project.scale_max - project.scale_min)
