import asyncio
from dataclasses import replace

import pytest
from conftest import INTERNAL_TOKEN, FakeConn, mcp_call, ticket

from app import state

HEADERS = {"X-User-Id": "u_1", "X-App-Token": "viewer-test", "Authorization": "Bearer good"}
PROVISION_TOKEN = "provision-key"
SHELL = {
    "exit_code": 0, "stdout": "", "stderr": "", "timed_out": False,
    "truncated": False, "duration_ms": 1,
}


@pytest.fixture
def provisioning(client, monkeypatch):
    monkeypatch.setattr(state, "settings", replace(
        state.settings, workspace_provision_token=PROVISION_TOKEN, workspace_start_wait_s=5
    ))


def seat(client, headers=HEADERS):
    return client.post("/workspace/v1/seat", headers=headers)


def workspace_conn(answers=None):
    conn = FakeConn(state.hub, target="workspace")
    conn.answers.update(answers or {})
    return conn


def connect_after_seat(supervisor, answers=None):
    def later():
        asyncio.get_running_loop().call_soon(state.hub.add, workspace_conn(answers))

    supervisor.on_seat = later


def test_s1_seat_created_and_replaced(client, supervisor, provisioning):
    response = seat(client)
    assert response.status_code == 200 and response.json() == {"status": "created"}
    assert supervisor.calls == [{
        "path": "/seats",
        "provision_token": PROVISION_TOKEN,
        "body": {"user_id": "u_1", "access_token": "good"},
    }]
    supervisor.status, supervisor.body = 200, {"seat": 1, "status": "replaced"}
    response = seat(client)
    assert response.status_code == 200 and response.json() == {"status": "replaced"}


def test_seat_full_maps_503(client, supervisor, provisioning):
    supervisor.status, supervisor.body = 503, {"detail": "workspace_full"}
    response = seat(client)
    assert response.status_code == 503 and response.json() == {"detail": "workspace_full"}


def test_s3_supervisor_unavailable(client, supervisor, provisioning, monkeypatch):
    supervisor.down = True
    response = seat(client)
    assert response.status_code == 503 and response.json() == {"detail": "workspace_unavailable"}
    supervisor.down = False
    supervisor.status, supervisor.body = 401, {"detail": "unauthorized"}
    assert seat(client).json() == {"detail": "workspace_unavailable"}
    calls = len(supervisor.calls)
    monkeypatch.setattr(state, "settings", replace(state.settings, workspace_provision_token=None))
    assert seat(client).json() == {"detail": "workspace_unavailable"}
    assert len(supervisor.calls) == calls


def test_s4_seat_user_checks(client, supervisor, provisioning):
    for headers, status in (
        ({"Authorization": "Bearer good"}, 400),
        ({**HEADERS, "X-App-Token": "wrong"}, 401),
        ({**HEADERS, "Authorization": "Bearer wrong"}, 401),
        ({**HEADERS, "Authorization": "Bearer good2"}, 401),
        ({**HEADERS, "Authorization": "Bearer down"}, 503),
    ):
        assert seat(client, headers).status_code == status
    assert supervisor.calls == []


def test_ticket_provisions_seat(client, supervisor, provisioning):
    connect_after_seat(supervisor)
    response = ticket(client, "screen")
    assert response.status_code == 200 and response.json()["ticket"]
    assert [call["body"]["user_id"] for call in supervisor.calls] == ["u_1"]
    assert ticket(client, "terminal").status_code == 200
    assert len(supervisor.calls) == 1
    assert state.hub._watchers == {}


def test_s6_connection_during_supervisor_call_is_seen(client, supervisor, provisioning):
    supervisor.on_seat = lambda: state.hub.add(workspace_conn())
    assert ticket(client, "screen").status_code == 200


def test_s7_ticket_workspace_starting(client, supervisor, monkeypatch, provisioning):
    monkeypatch.setattr(state, "settings", replace(state.settings, workspace_start_wait_s=0.05))
    response = ticket(client, "screen")
    assert response.status_code == 503 and response.json() == {"detail": "workspace_starting"}
    assert len(supervisor.calls) == 1
    assert state.hub._watchers == {}


def test_s8_ticket_provision_failure(client, supervisor, provisioning):
    supervisor.status, supervisor.body = 503, {"detail": "workspace_full"}
    response = ticket(client, "screen")
    assert response.status_code == 503 and response.json() == {"detail": "workspace_full"}
    supervisor.down = True
    assert ticket(client, "screen").json() == {"detail": "workspace_unavailable"}
    assert state.hub._watchers == {}


def test_s9_browse_reprovisions_from_remembered_token(client, supervisor, provisioning):
    headers = {"X-User-Id": "u_1", "X-Internal-Token": INTERNAL_TOKEN}
    body = {"task": "제목 조회", "site": "https://example.test", "placeholders": []}
    response = client.post("/computer/browse", json=body, headers=headers)
    assert response.status_code == 503 and response.json()["detail"].startswith("not_connected: ")
    assert supervisor.calls == []
    assert seat(client).status_code == 200
    connect_after_seat(supervisor, {"browse": {"ok": True, "data": {"result": "조회 성공"}}})
    response = client.post("/computer/browse", json=body, headers=headers)
    assert response.status_code == 200 and response.json() == {"ok": True, "result": "조회 성공"}
    assert [call["body"]["access_token"] for call in supervisor.calls] == ["good", "good"]


def test_s10_tools_reprovision_workspace_only(client, supervisor, provisioning):
    assert seat(client).status_code == 200
    connect_after_seat(supervisor, {"shell": {"ok": True, "data": SHELL}})
    local = mcp_call(client, "u_1", "computer_shell", {"target": "local", "command": "ls"})
    assert local["isError"] is True and len(supervisor.calls) == 1
    result = mcp_call(client, "u_1", "computer_shell", {"target": "workspace", "command": "ls"})
    assert not result.get("isError") and len(supervisor.calls) == 2


def test_s11_status_reprovisions_from_remembered_token(client, supervisor, provisioning):
    result = mcp_call(client, "u_1", "computer_status", {})
    assert result["structuredContent"]["workspace"]["connected"] is False
    assert supervisor.calls == []
    assert seat(client).status_code == 200
    connect_after_seat(supervisor)
    result = mcp_call(client, "u_1", "computer_status", {})
    workspace = result["structuredContent"]["workspace"]
    assert workspace == {"connected": True, "width": 1280, "height": 800}
    assert [call["body"]["access_token"] for call in supervisor.calls] == ["good", "good"]


def test_seat_connected_user_skips_supervisor(client, supervisor, provisioning):
    state.hub.add(workspace_conn())
    response = seat(client)
    assert response.status_code == 200 and response.json() == {"status": "connected"}
    assert supervisor.calls == []
    assert state.seats.remembered("u_1") == "Bearer good"


def test_seat_disconnected_user_calls_supervisor(client, supervisor, provisioning):
    response = seat(client)
    assert response.status_code == 200 and response.json() == {"status": "created"}
    assert len(supervisor.calls) == 1


def test_supervisor_401_forgets_remembered_token(client, supervisor, provisioning):
    supervisor.status, supervisor.body = 401, {"detail": "unauthorized"}
    assert seat(client).status_code == 503
    assert len(supervisor.calls) == 1
    assert state.seats.remembered("u_1") is None
    headers = {"X-User-Id": "u_1", "X-Internal-Token": INTERNAL_TOKEN}
    body = {"task": "제목 조회", "site": "https://example.test", "placeholders": []}
    response = client.post("/computer/browse", json=body, headers=headers)
    assert response.status_code == 503 and response.json()["detail"].startswith("not_connected: ")
    result = mcp_call(client, "u_1", "computer_shell", {"target": "workspace", "command": "ls"})
    assert result["isError"] is True
    assert len(supervisor.calls) == 1


def test_status_reports_both_executors_for_the_signed_in_user(client):
    def status(headers=HEADERS):
        return client.get("/workspace/v1/status", headers=headers)

    assert status().json() == {"local": {"connected": False}, "workspace": {"connected": False}}
    state.hub.add(FakeConn(state.hub, target="local"))
    state.hub.add(FakeConn(state.hub, user_id="u_2", target="workspace"))
    assert status().json() == {"local": {"connected": True}, "workspace": {"connected": False}}
    assert status({**HEADERS, "X-User-Id": "u_2"}).status_code == 401
