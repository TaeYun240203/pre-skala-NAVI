import json
from dataclasses import replace

import pytest
from conftest import INTERNAL_TOKEN, FakeConn, mcp_call, mcp_list, mcp_request

from app import state
from app.hub import deadline_for

TOOLS = ("computer_status", "computer_shell", "computer_screenshot", "computer_input")
SHELL = {
    "exit_code": 0, "stdout": "출력\n", "stderr": "", "timed_out": False,
    "truncated": False, "duration_ms": 15,
}
SCREEN = {"width": 1280, "height": 800}
PNG = (
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO"
    "+X2ioAAAAASUVORK5CYII="
)


@pytest.fixture
def executor(client):
    conn = FakeConn(state.hub, target="workspace")
    conn.answers.update(
        shell={"ok": True, "data": SHELL},
        screenshot={"ok": True, "data": SCREEN, "image": PNG},
        input={"ok": True, "data": SCREEN, "image": PNG},
    )
    assert state.hub.add(conn)
    return conn


def call(client, tool, **args):
    return mcp_call(client, "u_1", f"computer_{tool}", args)


def assert_error(result, code):
    assert result["isError"] is True
    assert "structuredContent" not in result
    [block] = result["content"]
    assert block["type"] == "text" and block["text"].startswith(f"{code}: ")


def test_t1_tool_names(client):
    assert set(mcp_list(client)) == set(TOOLS)


def test_t2_user_required(client):
    for tool in TOOLS:
        for user in (None, "   "):
            assert_error(mcp_call(client, user, tool, {}), "missing_user")


def test_t3_target_required(client):
    for tool in ("shell", "screenshot", "input"):
        for args in ({}, {"target": "phone"}):
            assert_error(call(client, tool, **args), "bad_argument")


def test_t4_shell_validation_and_default(client, executor):
    for args in (
        {"command": ""}, {"command": "   "}, {"command": "x" * 10_001},
        {"target": "local", "command": "x" * 2001},
        *({"timeout_s": value} for value in (0, 601, "60", True)),
    ):
        assert_error(call(client, "shell", **({"target": "workspace", "command": "ls"} | args)), "bad_argument")
    assert not executor.sent
    for args in ({}, {"timeout_s": None}):
        assert not call(client, "shell", target="workspace", command="ls", **args).get("isError")
        assert executor.sent[-1]["args"]["timeout_s"] == 60


def test_t5_connection_required_before_coordinate_range(client):
    assert_error(call(client, "shell", target="workspace", command="ls"), "not_connected")
    assert_error(call(client, "screenshot", target="workspace"), "not_connected")
    assert_error(call(client, "input", target="workspace", action="left_click", coordinate=[9999, 0]), "not_connected")


def test_t6_status_shape(client):
    offline = {"connected": False, "width": None, "height": None}
    assert call(client, "status")["structuredContent"] == {"local": offline, "workspace": offline}
    assert state.hub.add(FakeConn(state.hub, width=1232))
    assert call(client, "status")["structuredContent"] == {
        "local": {"connected": True, "width": 1232, "height": 800}, "workspace": offline
    }


def test_t7_shell_result(client, executor):
    result = call(client, "shell", target="workspace", command="printf 출력")
    assert not result.get("isError")
    assert result["structuredContent"] == SHELL
    [block] = result["content"]
    assert block["type"] == "text" and json.loads(block["text"]) == SHELL


def test_t8_screen_result(client, executor):
    result = call(client, "screenshot", target="workspace")
    image, text = result["content"]
    assert image == {"type": "image", "data": PNG, "mimeType": "image/png"}
    assert text["type"] == "text" and json.loads(text["text"]) == SCREEN
    assert result["structuredContent"] == SCREEN


def test_t9_input_validation(client, executor):
    for args in (
        {"action": "left_click"},
        *({"action": "left_click", "coordinate": value} for value in ([1280, 0], ["1", 2], [1, 2, 3])),
        {"action": "left_click_drag", "coordinate": [1, 2]},
        {"action": "scroll", "coordinate": [1, 2], "scroll_direction": "forward"},
        *(
            {"action": "scroll", "coordinate": [1, 2], "scroll_direction": "down", "scroll_amount": value}
            for value in (0, 21)
        ),
        {"action": "type"},
        {"action": "type", "text": "x" * 2001},
        {"action": "key", "text": "x" * 101},
        {"action": "wave"},
    ):
        assert_error(call(client, "input", target="workspace", **args), "bad_argument")
    assert not executor.sent


def test_t10_vault_placeholder_is_rejected(client, executor):
    assert_error(
        call(client, "input", target="workspace", action="type", text="{{vault:v_1.password}}"),
        "unsupported",
    )
    assert not executor.sent


def test_t11_deadlines():
    assert deadline_for("shell", "local", {"timeout_s": 60}) == 195
    assert deadline_for("shell", "workspace", {"timeout_s": 60}) == 75
    assert deadline_for("screenshot", "local", {}) == 150
    assert deadline_for("input", "workspace", {}) == 60
    assert deadline_for("browse", "workspace", {}) == 600


def test_t12_executor_denial(client, executor):
    executor.answers["shell"] = {"ok": False, "error": "denied", "message": "승인이 거절되었습니다."}
    assert_error(call(client, "shell", target="workspace", command="ls"), "denied")


def test_t13_mcp_is_internal_and_post_only(client):
    assert client.get("/computer/mcp", headers={"X-Internal-Token": INTERNAL_TOKEN}).status_code == 405
    headers, body = mcp_request("computer_status", {}, "u_1")
    headers["X-Amz-Cf-Id"] = "proxy"
    assert client.post("/computer/mcp", headers=headers, json=body).status_code == 404


def test_t14_unused_arguments_and_scroll_default(client, executor):
    call(client, "input", target="workspace", action="left_click", coordinate=[1, 2], text="무시")
    assert executor.sent[-1]["args"] == {"action": "left_click", "coordinate": [1, 2]}
    for args in ({}, {"scroll_amount": None}):
        call(client, "input", target="workspace", action="scroll", coordinate=[1, 2], scroll_direction="up", **args)
        assert executor.sent[-1]["args"]["scroll_amount"] == 3


def test_t15_malformed_executor_results(client, executor):
    for answer in (
        {"ok": "yes", "data": SHELL},
        {"ok": True, "data": "출력"},
        {"ok": True, "data": {**SHELL, "exit_code": "0"}},
    ):
        executor.answers["shell"] = answer
        assert_error(call(client, "shell", target="workspace", command="ls"), "failed")
    executor.answers["screenshot"] = {"ok": True, "data": SCREEN}
    assert_error(call(client, "screenshot", target="workspace"), "failed")


def test_internal_token_accepted(client):
    headers, body = mcp_request("computer_status", {}, "u_1")
    missing = {key: value for key, value in headers.items() if key != "X-Internal-Token"}
    for sent in (missing, {**headers, "X-Internal-Token": "other-key"}):
        response = client.post("/computer/mcp", headers=sent, json=body)
        assert response.status_code == 401 and response.json()["detail"]
    response = client.post("/computer/mcp", headers=headers, json=body)
    assert response.status_code == 200 and not response.json()["result"].get("isError")


def test_internal_unset_denies(client, monkeypatch):
    monkeypatch.setattr(state, "settings", replace(state.settings, internal_token=None))
    headers, body = mcp_request("computer_status", {}, "u_1")
    missing = {key: value for key, value in headers.items() if key != "X-Internal-Token"}
    for sent in (missing, headers):
        response = client.post("/computer/mcp", headers=sent, json=body)
        assert response.status_code == 401 and response.json()["detail"]
    browse = {"task": "x", "site": "https://example.test", "placeholders": []}
    for sent in ({"X-User-Id": "u_1"}, {"X-User-Id": "u_1", "X-Internal-Token": "internal-key"}):
        assert client.post("/computer/browse", headers=sent, json=browse).status_code == 401
