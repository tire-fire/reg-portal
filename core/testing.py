"""PostgreSQL concurrency test helpers."""

from concurrent.futures import Future
from time import monotonic, sleep

from django.db import connection, transaction


def submit_blocked(pool, action, *args, **kwargs):
    """Start a writer and wait until this transaction actually blocks it."""
    backend_pid = Future()

    def write():
        try:
            with transaction.atomic(), connection.cursor() as cursor:
                cursor.execute("SET LOCAL lock_timeout = '10s'")
                cursor.execute("SELECT pg_backend_pid()")
                backend_pid.set_result(cursor.fetchone()[0])
                return action(*args, **kwargs)
        finally:
            connection.close()

    worker = pool.submit(write)
    pid = backend_pid.result(timeout=5)
    deadline = monotonic() + 5
    with connection.cursor() as cursor:
        while monotonic() < deadline:
            cursor.execute("SELECT pg_backend_pid() = ANY(pg_blocking_pids(%s))", [pid])
            if cursor.fetchone()[0]:
                return worker
            if worker.done():
                worker.result()
                break
            sleep(0.01)
    raise AssertionError(f"{action.__name__} did not wait for the test transaction")
