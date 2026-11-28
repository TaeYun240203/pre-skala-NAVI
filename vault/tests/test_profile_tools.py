import json
import os
from concurrent.futures import ThreadPoolExecutor

import pytest
from conftest import TEST_KEY, app_headers, mcp_call, mcp_request
from psycopg import connect

from app import secret


def write(client, tool, field, value, user="u_1"):
    return mcp_call(
        client, user, f"vault_{tool}_profile", {"field": field, "value": value}
    )


def metadata(result):
    assert not result["isError"]
    return json.loads(result["content"][0]["text"])


def assert_error(result, code):
    assert result["isError"]
    assert result["content"][0]["text"].startswith(f"{code}:")


def stored(user, field):
    with connect(os.environ["DATABASE_URL"]) as conn:
        return conn.execute(
            "SELECT sealed, updated_at FROM vault.items WHERE user_id=%s AND kind='profile' AND site=%s",
            (user, field),
        ).fetchone()


def test_save_update_and_replay(client):
    saved = metadata(write(client, "save", "나이", "만 12세"))
    assert saved.keys() == {"id", "field"} and saved["field"] == "age"
    first = stored("u_1", "age")
    assert secret.unseal(TEST_KEY, "u_1", "profile", "age", first[0]) == {"age": "12"}
    assert metadata(write(client, "save", "age", "12살")) == saved
    assert_error(write(client, "save", "age", "13"), "already_exists")
    assert stored("u_1", "age") == first

    assert_error(write(client, "update", "age", "13", "u_2"), "not_found")
    assert metadata(write(client, "update", "age", "13")) == saved
    second = stored("u_1", "age")
    assert secret.unseal(TEST_KEY, "u_1", "profile", "age", second[0]) == {"age": "13"}
    assert metadata(write(client, "update", "나이", "13세")) == saved
    assert stored("u_1", "age") == second


def test_profile_is_listed_privately_and_excluded_from_browsing(client, relay):
    value = "distinct-private-nickname"
    saved = metadata(write(client, "save", "nickname", value))
    listed = client.get("/vault/v1/items", headers=app_headers("u_1"))
    (row,) = listed.json()["items"]
    assert row["id"] == saved["id"] and row["kind"] == "profile"
    assert (
        row["label"] == "별명" and row["fields"] == ["nickname"] and row["hint"] is None
    )
    assert value not in listed.text and value not in str(saved)
    assert value.encode() not in stored("u_1", "nickname")[0]
    assert client.get("/vault/v1/items", headers=app_headers("u_2")).json() == {
        "items": []
    }
    assert metadata(mcp_call(client, "u_1", "vault_sites", {})) == {"items": []}

    site = "https://example.test"
    result = mcp_call(client, "u_1", "browse", {"task": "페이지 열기", "site": site})
    assert not result["isError"]
    assert json.loads(relay.requests[0].content)["placeholders"] == []
    for field in ("nickname", "password"):
        response = client.post(
            "/vault/v1/resolve",
            headers=app_headers("u_1"),
            json={
                "origin": site,
                "placeholders": ["{{vault:" + saved["id"] + "." + field + "}}"],
            },
        )
        assert response.status_code >= 400 and value not in response.text


@pytest.mark.parametrize("tool", ["save", "update"])
def test_profile_write_has_no_implicit_user(client, tool):
    assert_error(write(client, tool, "age", "12", None), "missing_user")
    headers, body = mcp_request(
        f"vault_{tool}_profile", {"field": "age", "value": "12"}, "u_1"
    )
    headers.pop("X-Internal-Token")
    assert client.post("/vault/mcp", headers=headers, json=body).status_code == 401
    assert stored("u_1", "age") is None


@pytest.mark.parametrize(
    ("field", "value"),
    [("age", "132"), ("age", "-1"), ("password", "never-echo-this-credential")],
)
def test_invalid_profile_write(client, field, value):
    result = write(client, "save", field, value)
    assert result["isError"] and value not in result["content"][0]["text"]
    assert client.get("/vault/v1/items", headers=app_headers("u_1")).json() == {
        "items": []
    }


def test_concurrent_different_saves_create_only_once(client):
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(
            pool.map(lambda v: write(client, "save", "age", v), ["12", "13"])
        )
    assert sorted(r["isError"] for r in results) == [False, True]
    assert_error(next(r for r in results if r["isError"]), "already_exists")
