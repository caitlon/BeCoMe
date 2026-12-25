"""ReleasingRoute releases the services of a sync endpoint, and every such route is one."""

import inspect
import typing
from typing import Annotated
from unittest.mock import MagicMock

import pytest
from fastapi import Depends

from api.routes.releasing_route import ReleasingRoute
from api.services.base import BaseService
from tests.unit.api.route_table import api_routes, route_key

# FastAPI reads the signature of an endpoint, and takes a service only as a dependency.
_Service = Annotated[BaseService, Depends(lambda: None)]


class TestReleasingRoute:
    """The endpoint of the route releases what it was given."""

    @pytest.mark.parametrize("fails", [False, True], ids=["returns", "raises"])
    def test_releases_every_service_of_a_sync_endpoint(self, fails):
        # GIVEN
        first, second = MagicMock(spec=BaseService), MagicMock(spec=BaseService)

        def endpoint(first: _Service, second: _Service, other: int) -> int:
            first.release_connection.assert_not_called()
            if fails:
                raise RuntimeError("no answer")
            return other

        call = ReleasingRoute("/x", endpoint).endpoint

        # WHEN
        if fails:
            with pytest.raises(RuntimeError, match="no answer"):
                call(first=first, second=second, other=7)
        else:
            assert call(first=first, second=second, other=7) == 7

        # THEN
        first.release_connection.assert_called_once_with()
        second.release_connection.assert_called_once_with()

    def test_leaves_a_coroutine_endpoint_as_it_is(self):
        async def endpoint() -> None:
            return None

        assert ReleasingRoute("/x", endpoint).endpoint is endpoint


def test_every_sync_route_with_a_database_service_is_a_releasing_route():
    """A new router has to set ``route_class``, or its routes keep their connection."""
    # GIVEN the sync routes of the real app that take a database service
    routes = []
    for route in api_routes():
        endpoint = inspect.unwrap(route.endpoint)
        if not inspect.iscoroutinefunction(endpoint) and any(
            isinstance(hint, type) and issubclass(hint, BaseService)
            for hint in typing.get_type_hints(endpoint).values()
        ):
            routes.append(route)

    # THEN
    assert routes, "no route with a database service was found"
    assert [route_key(route) for route in routes if not isinstance(route, ReleasingRoute)] == []
