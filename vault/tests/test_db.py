import os

from conftest import app_headers
from psycopg import connect

_ITEMS = "/vault/v1/items"


def test_pool_drops_connection_closed_by_server(client):
    assert client.get(_ITEMS, headers=app_headers("u_1")).status_code == 200

    with connect(os.environ["DATABASE_URL"], autocommit=True) as conn:
        killed = conn.execute(
            "SELECT pg_terminate_backend(pid) FROM pg_stat_activity"
            " WHERE datname = current_database() AND pid <> pg_backend_pid()"
        ).fetchall()
    assert killed

    assert client.get(_ITEMS, headers=app_headers("u_1")).status_code == 200
