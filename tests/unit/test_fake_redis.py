"""The shared fake Redis is one store for every thread, from the first command on."""

import threading
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor

import fakeredis

from tests.shared.fake_redis import shared_fake_redis


def test_threads_that_connect_together_count_in_one_store() -> None:
    """
    GIVEN a fake server that takes a moment to create a database, and a shared client on it
    WHEN ten threads send their first increment together
    THEN each gets a number of its own, so all of them reached the same database
    """
    server = fakeredis.FakeServer()
    databases = server.dbs
    assert isinstance(databases, defaultdict)
    create = databases.default_factory
    assert create is not None

    def create_slowly():
        time.sleep(0.02)
        return create()

    databases.default_factory = create_slowly
    client = shared_fake_redis(server)
    callers = 10
    start = threading.Barrier(callers, timeout=10)

    def first_increment() -> int:
        start.wait()
        return int(client.incr("counter"))

    with ThreadPoolExecutor(max_workers=callers) as pool:
        futures = [pool.submit(first_increment) for _ in range(callers)]
        counts = [future.result() for future in futures]

    assert sorted(counts) == list(range(1, callers + 1))
