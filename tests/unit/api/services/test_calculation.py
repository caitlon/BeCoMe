"""Unit tests for CalculationService."""

from datetime import UTC, datetime
from unittest.mock import MagicMock
from uuid import UUID, uuid4

import pytest
from sqlalchemy.dialects import postgresql

from api.db.models import CalculationResult, ExpertOpinion, Project
from api.services.calculation_service import CalculationService


class TestCalculationServiceGetResult:
    """Tests for CalculationService.get_result method."""

    def test_returns_result_when_found(self):
        """Returns calculation result when it exists."""
        # GIVEN
        project_id = uuid4()
        expected = CalculationResult(
            id=uuid4(),
            project_id=project_id,
            best_compromise_lower=30.0,
            best_compromise_peak=50.0,
            best_compromise_upper=70.0,
            arithmetic_mean_lower=25.0,
            arithmetic_mean_peak=50.0,
            arithmetic_mean_upper=75.0,
            median_lower=30.0,
            median_peak=55.0,
            median_upper=80.0,
            max_error=2.5,
            num_experts=3,
            calculated_at=datetime.now(UTC),
        )
        mock_session = MagicMock()
        mock_session.exec.return_value.first.return_value = expected
        service = CalculationService(mock_session)

        # WHEN
        result = service.get_result(project_id)

        # THEN
        assert result == expected

    def test_returns_none_when_not_found(self):
        """Returns None when no result exists."""
        # GIVEN
        mock_session = MagicMock()
        mock_session.exec.return_value.first.return_value = None
        service = CalculationService(mock_session)

        # WHEN
        result = service.get_result(uuid4())

        # THEN
        assert result is None


def _build_single_opinion_service(
    lower: float,
    peak: float,
    upper: float,
    *,
    scale_min: float = 0.0,
    scale_max: float = 100.0,
    scale_unit: str = "",
) -> tuple[CalculationService, UUID]:
    """Build a CalculationService with one opinion and a mock session.

    :param lower: Lower bound of fuzzy number
    :param peak: Peak of fuzzy number
    :param upper: Upper bound of fuzzy number
    :param scale_min: Project scale minimum
    :param scale_max: Project scale maximum
    :param scale_unit: Project scale unit. Defaults to unitless, matching the
        Likert scale's own default so existing callers keep testing that case.
    :return: Tuple of (service, project_id)
    """
    project_id = uuid4()
    opinion = ExpertOpinion(
        id=uuid4(),
        project_id=project_id,
        user_id=uuid4(),
        position="Expert",
        lower_bound=lower,
        peak=peak,
        upper_bound=upper,
        created_at=datetime.now(UTC),
        updated_at=datetime.now(UTC),
    )
    project = Project(
        id=project_id,
        name="Test",
        admin_id=uuid4(),
        scale_min=scale_min,
        scale_max=scale_max,
        scale_unit=scale_unit,
    )
    mock_session = MagicMock()
    mock_session.exec.return_value.all.return_value = [opinion]
    mock_session.exec.return_value.first.return_value = None
    mock_session.get.return_value = project
    return CalculationService(mock_session), project_id


class TestCalculationServiceRecalculate:
    """Tests for CalculationService.recalculate method."""

    def test_deletes_result_when_no_opinions(self):
        """Deletes existing result when all opinions are removed."""
        # GIVEN
        project_id = uuid4()
        existing_result = CalculationResult(
            id=uuid4(),
            project_id=project_id,
            best_compromise_lower=30.0,
            best_compromise_peak=50.0,
            best_compromise_upper=70.0,
            arithmetic_mean_lower=25.0,
            arithmetic_mean_peak=50.0,
            arithmetic_mean_upper=75.0,
            median_lower=30.0,
            median_peak=55.0,
            median_upper=80.0,
            max_error=2.5,
            num_experts=3,
            calculated_at=datetime.now(UTC),
        )
        mock_session = MagicMock()
        mock_session.exec.return_value.all.return_value = []
        mock_session.exec.return_value.first.return_value = existing_result
        service = CalculationService(mock_session)

        # WHEN
        result = service.recalculate(project_id)

        # THEN
        assert result is None
        mock_session.delete.assert_called_once_with(existing_result)
        mock_session.commit.assert_called()

    def test_creates_result_with_single_opinion(self):
        """Creates result when single opinion exists."""
        # GIVEN
        service, project_id = _build_single_opinion_service(20.0, 50.0, 80.0)

        # WHEN
        result = service.recalculate(project_id)

        # THEN
        assert result is not None
        assert result.num_experts == 1
        assert result.best_compromise_lower == 20.0
        assert result.best_compromise_peak == 50.0
        assert result.best_compromise_upper == 80.0

    def test_calculates_with_multiple_opinions(self):
        """Creates result with correct calculation for multiple opinions."""
        # GIVEN
        project_id = uuid4()
        opinions = [
            ExpertOpinion(
                id=uuid4(),
                project_id=project_id,
                user_id=uuid4(),
                position="Expert 1",
                lower_bound=20.0,
                peak=40.0,
                upper_bound=60.0,
                created_at=datetime.now(UTC),
                updated_at=datetime.now(UTC),
            ),
            ExpertOpinion(
                id=uuid4(),
                project_id=project_id,
                user_id=uuid4(),
                position="Expert 2",
                lower_bound=30.0,
                peak=50.0,
                upper_bound=70.0,
                created_at=datetime.now(UTC),
                updated_at=datetime.now(UTC),
            ),
            ExpertOpinion(
                id=uuid4(),
                project_id=project_id,
                user_id=uuid4(),
                position="Expert 3",
                lower_bound=40.0,
                peak=60.0,
                upper_bound=80.0,
                created_at=datetime.now(UTC),
                updated_at=datetime.now(UTC),
            ),
        ]
        project = Project(
            id=project_id,
            name="Test",
            admin_id=uuid4(),
            scale_min=0.0,
            scale_max=100.0,
        )
        mock_session = MagicMock()
        mock_session.exec.return_value.all.return_value = opinions
        mock_session.exec.return_value.first.return_value = None
        mock_session.get.return_value = project
        service = CalculationService(mock_session)

        # WHEN
        result = service.recalculate(project_id)

        # THEN
        assert result is not None
        assert result.num_experts == 3
        mock_session.add.assert_called()

    def test_updates_existing_result(self):
        """Updates existing result instead of creating new."""
        # GIVEN
        project_id = uuid4()
        opinion = ExpertOpinion(
            id=uuid4(),
            project_id=project_id,
            user_id=uuid4(),
            position="Expert",
            lower_bound=20.0,
            peak=50.0,
            upper_bound=80.0,
            created_at=datetime.now(UTC),
            updated_at=datetime.now(UTC),
        )
        existing_result = CalculationResult(
            id=uuid4(),
            project_id=project_id,
            best_compromise_lower=10.0,
            best_compromise_peak=30.0,
            best_compromise_upper=50.0,
            arithmetic_mean_lower=10.0,
            arithmetic_mean_peak=30.0,
            arithmetic_mean_upper=50.0,
            median_lower=10.0,
            median_peak=30.0,
            median_upper=50.0,
            max_error=1.0,
            num_experts=1,
            calculated_at=datetime.now(UTC),
        )
        project = Project(
            id=project_id,
            name="Test",
            admin_id=uuid4(),
            scale_min=0.0,
            scale_max=100.0,
        )

        mock_session = MagicMock()
        # First call for opinions, second for existing result
        mock_session.exec.return_value.all.return_value = [opinion]
        mock_session.exec.return_value.first.return_value = existing_result
        mock_session.get.return_value = project
        service = CalculationService(mock_session)

        # WHEN
        result = service.recalculate(project_id)

        # THEN
        assert result is existing_result
        assert result.best_compromise_lower == 20.0
        assert result.best_compromise_peak == 50.0
        assert result.best_compromise_upper == 80.0
        mock_session.add.assert_called()
        mock_session.commit.assert_called()

    @pytest.mark.parametrize("stored", [False, True], ids=["new-row", "stale-row"])
    def test_every_number_lands_in_its_own_column(self, stored):
        """
        GIVEN three opinions whose mean, median and compromise all differ
        WHEN the project is recalculated, with no stored result and with a stale one
        THEN each column of the row holds its own number
        """
        # GIVEN
        project_id = uuid4()
        expected = {
            "best_compromise_lower": 25.0,
            "best_compromise_peak": 45.0,
            "best_compromise_upper": 61.5,
            "arithmetic_mean_lower": 30.0,
            "arithmetic_mean_peak": 50.0,
            "arithmetic_mean_upper": 63.0,
            "median_lower": 20.0,
            "median_peak": 40.0,
            "median_upper": 60.0,
            "max_error": pytest.approx(23 / 6),
            "num_experts": 3,
        }
        row = CalculationResult(project_id=project_id, **dict.fromkeys(expected, -1))
        mock_session = MagicMock()
        mock_session.exec.return_value.all.return_value = [
            ExpertOpinion(user_id=uuid4(), lower_bound=lower, peak=peak, upper_bound=upper)
            for lower, peak, upper in [(10.0, 20.0, 30.0), (20.0, 40.0, 60.0), (60.0, 90.0, 99.0)]
        ]
        mock_session.exec.return_value.first.return_value = row if stored else None

        # WHEN
        result = CalculationService(mock_session).recalculate(project_id)

        # THEN
        assert (result is row) is stored
        assert result.project_id == project_id
        assert result.model_dump(exclude={"id", "project_id", "calculated_at"}) == expected

    @pytest.mark.parametrize(
        ("peak", "time_moves"), [(60.0, True), (50.0, False)], ids=["new-numbers", "same-numbers"]
    )
    def test_the_time_of_the_result_is_that_of_its_numbers(self, peak, time_moves):
        """
        GIVEN a result stored earlier
        WHEN a recalculation finds other numbers, or the same ones
        THEN the time of the row moves with new numbers and stays with the same ones
        """
        # GIVEN
        earlier = datetime(2026, 1, 1, tzinfo=UTC)
        service, project_id = _build_single_opinion_service(20.0, 50.0, 80.0)
        row = service.recalculate(project_id)
        assert row is not None
        row.calculated_at = earlier
        opinion = ExpertOpinion(user_id=uuid4(), lower_bound=20.0, peak=peak, upper_bound=80.0)
        service.session.exec.return_value.all.return_value = [opinion]
        service.session.exec.return_value.first.return_value = row

        # WHEN
        before = datetime.now(UTC)
        result = service.recalculate(project_id)

        # THEN
        assert result is row
        assert result.best_compromise_peak == peak
        if time_moves:
            assert before <= result.calculated_at <= datetime.now(UTC)
        else:
            assert result.calculated_at == earlier


class TestCalculationServiceStageRecalculation:
    """Tests for CalculationService.stage_recalculation method."""

    def test_flushes_result_without_committing(self):
        """Stages the new result in the caller's transaction and leaves the commit to it."""
        # GIVEN
        service, project_id = _build_single_opinion_service(20.0, 50.0, 80.0)

        # WHEN
        result = service.stage_recalculation(project_id)

        # THEN
        assert result is not None
        assert result.best_compromise_peak == 50.0
        service.session.add.assert_called_once_with(result)
        service.session.flush.assert_called_once()
        service.session.commit.assert_not_called()

    def test_locks_the_project_row_before_reading_opinions(self):
        """The first statement locks the project row in a mode that does not block opinion inserts."""
        # GIVEN
        service, project_id = _build_single_opinion_service(20.0, 50.0, 80.0)

        # WHEN
        service.stage_recalculation(project_id)

        # THEN the lock comes before the opinions query
        first, second = (c.args[0] for c in service.session.exec.call_args_list[:2])
        first_sql = str(first.compile(dialect=postgresql.dialect()))
        assert "FROM projects" in first_sql
        assert first_sql.endswith("FOR NO KEY UPDATE")
        assert "expert_opinions" in str(second.compile(dialect=postgresql.dialect()))

    @pytest.mark.parametrize(("row", "expected"), [(MagicMock(), True), (None, False)])
    def test_lock_project_reports_whether_the_project_row_was_locked(self, row, expected):
        """lock_project returns True for a locked row and False when the project is gone."""
        # GIVEN
        mock_session = MagicMock()
        mock_session.exec.return_value.first.return_value = row
        service = CalculationService(mock_session)

        # WHEN
        locked = service.lock_project(uuid4())

        # THEN
        assert locked is expected

    def test_deletes_result_without_committing_when_no_opinions(self):
        """Stages the removal of the result when no opinions are left, without a commit."""
        # GIVEN
        project_id = uuid4()
        existing_result = CalculationResult(id=uuid4(), project_id=project_id, num_experts=1)
        mock_session = MagicMock()
        mock_session.exec.return_value.all.return_value = []
        mock_session.exec.return_value.first.return_value = existing_result
        service = CalculationService(mock_session)

        # WHEN
        result = service.stage_recalculation(project_id)

        # THEN
        assert result is None
        mock_session.delete.assert_called_once_with(existing_result)
        mock_session.flush.assert_called_once()
        mock_session.commit.assert_not_called()

    def test_recalculate_commits_and_refreshes_the_staged_result(self):
        """recalculate keeps committing on its own and returns the refreshed result."""
        # GIVEN
        service, project_id = _build_single_opinion_service(20.0, 50.0, 80.0)

        # WHEN
        result = service.recalculate(project_id)

        # THEN
        service.session.commit.assert_called_once()
        service.session.refresh.assert_called_once_with(result)
