from concurrent.futures import ThreadPoolExecutor

from conftest import mcp_call, send


def say(client, user_id, text, **arguments):
    return mcp_call(client, user_id, "send_chat", {"text": text, **arguments})


def error_code(result):
    assert result["isError"] is True
    return result["content"][0]["text"].split(":", 1)[0]


def history(client, user_id):
    response = client.get("/chat/v1/messages?limit=100", headers={"X-User-Id": user_id})
    return response.json()["messages"]


def test_r1_sequential_ids(client):
    ids = [send(client, "u_1", f"글 {n}", f"c{n}").json()["message"]["id"] for n in range(3)]
    assert ids == [1, 2, 3]


def test_r2_ids_per_user(client):
    ids = {"u_3": [], "u_4": []}
    for n in range(3):
        for user, collected in ids.items():
            collected.append(send(client, user, f"글 {n}", f"{user}-{n}").json()["message"]["id"])
    assert ids == {"u_3": [1, 2, 3], "u_4": [1, 2, 3]}


def test_r3_concurrent_ids(client):
    with ThreadPoolExecutor(max_workers=20) as pool:
        responses = list(pool.map(lambda n: send(client, "u_1", f"글 {n}", f"c{n}"), range(20)))
    assert all(response.status_code == 201 for response in responses)
    assert sorted(response.json()["message"]["id"] for response in responses) == list(range(1, 21))


def test_r4_same_dedupe_key_stores_once(client):
    first = say(client, "u_1", "안녕", dedupe_key="t_1-1")["structuredContent"]
    second = say(client, "u_1", "안녕", dedupe_key="t_1-1")["structuredContent"]
    assert first == second
    assert len(history(client, "u_1")) == 1


def test_r5_dedupe_conflict(client):
    say(client, "u_1", "안녕", dedupe_key="t_1-1")
    assert error_code(say(client, "u_1", "다른 글", dedupe_key="t_1-1")) == "dedupe_conflict"


def test_r6_dedupe_key_per_user(client):
    assert not say(client, "u_3", "안녕", dedupe_key="k")["isError"]
    assert not say(client, "u_4", "안녕", dedupe_key="k")["isError"]
    assert len(history(client, "u_3")) == 1
    assert len(history(client, "u_4")) == 1


def test_r7_press_latest_button(client):
    agent_id = say(client, "u_1", "취소할까요?", buttons=["네", "아니요"])["structuredContent"]["id"]
    response = send(client, "u_1", "네", "c1", reply_to=agent_id)
    assert response.status_code == 201
    message = response.json()["message"]
    assert message["source"] == "button"
    assert message["reply_to"] == agent_id


def test_r8_button_survives_typed_message(client):
    agent_id = say(client, "u_1", "취소할까요?", buttons=["네"])["structuredContent"]["id"]
    assert send(client, "u_1", "잠깐만", "c1").status_code == 201
    assert send(client, "u_1", "네", "c2", reply_to=agent_id).status_code == 201


def test_r9_newer_agent_message_keeps_button(client):
    agent_id = say(client, "u_1", "취소할까요?", buttons=["네"])["structuredContent"]["id"]
    say(client, "u_1", "참고로 하나 더", kind="proactive")
    assert send(client, "u_1", "네", "c1", reply_to=agent_id).status_code == 201


def test_button_must_reference_own_agent_message(client):
    agent_id = say(client, "u_1", "취소할까요?", buttons=["네"])["structuredContent"]["id"]
    assert send(client, "u_2", "네", "c1", reply_to=agent_id).status_code == 409
    own_user = send(client, "u_2", "네", "c2").json()["message"]["id"]
    assert send(client, "u_2", "네", "c3", reply_to=own_user).status_code == 409


def test_r10_button_pressed_once(client):
    agent_id = say(client, "u_1", "취소할까요?", buttons=["네"])["structuredContent"]["id"]
    assert send(client, "u_1", "네", "c1", reply_to=agent_id).status_code == 201
    assert send(client, "u_1", "네", "c2", reply_to=agent_id).status_code == 409


def test_r11_text_must_match_button(client):
    agent_id = say(client, "u_1", "취소할까요?", buttons=["네"])["structuredContent"]["id"]
    assert send(client, "u_1", "글쎄", "c1", reply_to=agent_id).status_code == 409


def test_r12_text_length(client):
    assert send(client, "u_1", "", "c1").status_code == 422
    assert send(client, "u_1", "   ", "c2").status_code == 422
    assert send(client, "u_1", "가" * 2001, "c3").status_code == 422
    assert send(client, "u_1", "가" * 2000, "c4").status_code == 201


def test_r13_buttons(client):
    for buttons in (["1", "2", "3", "4", "5"], [""], ["   "], ["가" * 21]):
        assert error_code(say(client, "u_1", "고르세요", buttons=buttons)) == "bad_buttons"
    assert not say(client, "u_1", "고르세요", buttons=["가" * 20] * 4)["isError"]


def test_r14_kind_and_notify(client):
    assert error_code(say(client, "u_1", "안녕", kind="later")) == "bad_argument"
    assert error_code(say(client, "u_1", "안녕", notify="loud")) == "bad_argument"
    say(client, "u_1", "안녕")
    read = mcp_call(client, "u_1", "read_chat", {})["structuredContent"]["messages"]
    assert [message["kind"] for message in read] == ["reply"]
    assert [message["notify"] for message in history(client, "u_1")] == ["alert"]


def test_r15_counts_code_points(client):
    text = "가😀" * 1000
    assert not say(client, "u_1", text)["isError"]
    assert history(client, "u_1")[0]["text"] == text


def test_r16_app_prefix_rejected(client):
    assert error_code(say(client, "u_1", "안녕", dedupe_key="app:c1")) == "bad_argument"
    assert history(client, "u_1") == []


def test_r17_nul_rejected(client):
    nul = "가\x00나"
    for arguments in (
        {"text": nul},
        {"text": "안녕", "buttons": [nul]},
        {"text": "안녕", "dedupe_key": nul},
        {"text": "안녕", "trigger_id": nul},
    ):
        assert error_code(mcp_call(client, "u_1", "send_chat", arguments)) == "bad_argument"
    assert send(client, "u_1", nul, "c1").status_code == 422
    assert history(client, "u_1") == []
