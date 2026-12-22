"""A fake Redis that several threads can share from their first command on."""

import fakeredis


def shared_fake_redis(server: fakeredis.FakeServer | None = None) -> fakeredis.FakeStrictRedis:
    """Return a client whose database exists before any thread uses it.

    fakeredis 2.41.0 creates a database when a connection first looks it up, without a lock.
    Threads that open their first connections together can each get a database of their own, and
    a counter they share then counts apart in each. One command sent here creates it once.

    :param server: The fake server to use, a new one when None, so no test sees another's keys
    :return: The client, with its database open
    """
    if server is None:
        server = fakeredis.FakeServer()
    client = fakeredis.FakeStrictRedis(server=server)
    client.ping()
    return client
