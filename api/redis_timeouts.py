"""How long a Redis client of the application waits for the store.

Seconds, on connect and on read. Every client takes the same values, so an unreachable
store cannot hold a request, and the check at startup waits as long as a request would.
"""

REDIS_TIMEOUTS = {"socket_connect_timeout": 2, "socket_timeout": 2}
