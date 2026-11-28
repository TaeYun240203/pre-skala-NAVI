import json
import os

from conftest import TEST_KEY, app_headers, mcp_call
from psycopg import connect
from psycopg.rows import dict_row

from app.secret import unseal


def test_profile_answers_are_encrypted_and_visible_only_as_metadata(client):
    headers = app_headers("u_1")
    answers = {
        "nationality": ("예시 국적", "국적"),
        "name": ("테스트 이름", "이름"),
        "age": ("026", "나이"),
        "phone": ("+82 10-0000-0000", "전화번호"),
        "occupation": ("예시 직무", "직업"),
    }
    for field, (value, _) in answers.items():
        response = client.put(
            f"/vault/v1/profile/{field}", headers=headers, json={"value": value}
        )
        assert response.status_code == 204
        assert response.content == b""

    def listed(user_headers):
        response = client.get("/vault/v1/items", headers=user_headers)
        assert response.status_code == 200
        return response.json()["items"]

    original_ids = {item["fields"][0]: item["id"] for item in listed(headers)}
    wrong_user = headers | {"X-User-Id": "u_2"}
    assert client.put(
        "/vault/v1/profile/phone", headers=wrong_user, json={"value": "123"}
    ).status_code == 401
    assert listed(app_headers("u_2")) == []

    response = client.put(
        "/vault/v1/profile/name", headers=headers, json={"value": "  변경한 이름  "}
    )
    assert response.status_code == 204
    answers["name"] = ("변경한 이름", "이름")
    answers["age"] = ("26", "나이")
    rows = listed(headers)
    assert len(rows) == len(answers)
    assert {item["fields"][0]: item["id"] for item in rows} == original_ids
    for item in rows:
        field = item["fields"][0]
        assert item == {
            "id": original_ids[field],
            "kind": "profile",
            "site": "",
            "label": answers[field][1],
            "fields": [field],
            "hint": None,
            "updated_at": item["updated_at"],
        }

    with connect(os.environ["DATABASE_URL"], row_factory=dict_row) as conn:
        stored = conn.execute(
            "SELECT site, sealed FROM vault.items WHERE user_id = %s AND kind = 'profile'",
            ("u_1",),
        ).fetchall()
    assert {
        row["site"]: unseal(TEST_KEY, "u_1", "profile", row["site"], row["sealed"])
        for row in stored
    } == {field: {field: value} for field, (value, _) in answers.items()}
    sites = mcp_call(client, "u_1", "vault_sites", {})
    assert json.loads(sites["content"][0]["text"]) == {"items": []}


def test_profile_rejects_invalid_answers(client):
    headers = app_headers("u_1")
    for field, value in (
        ("unknown", "example"),
        ("nationality", "x" * 81),
        ("name", "합성\n이름"),
        ("name", "example\u200b"),
        ("age", "131"),
        ("age", "１２"),
        ("age", 26),
        ("phone", " " * 2),
        ("occupation", None),
    ):
        response = client.put(
            f"/vault/v1/profile/{field}", headers=headers, json={"value": value}
        )
        assert response.status_code == 422
        assert response.json()["detail"].startswith("bad_argument: ")
    assert client.get("/vault/v1/items", headers=headers).json() == {"items": []}
