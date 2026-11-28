import importlib.util
import json
from pathlib import Path

import httpx
import pytest

spec = importlib.util.spec_from_file_location("live_check", Path(__file__).resolve().parents[2] / "tools/live_check.py")
live_check = importlib.util.module_from_spec(spec)
spec.loader.exec_module(live_check)


@pytest.mark.parametrize("provider", ["openai", "anthropic"])
def test_live_check_subscribes_before_inject_and_requires_matching_agent(monkeypatch, provider):
    events = []
    replies = iter([
        {"type": "message", "message": {"id": 4, "role": "agent", "text": "old"}},
        {"type": "message", "message": {"id": 5, "role": "user", "text": "typed"}},
        {"type": "message", "message": {"id": 6, "role": "agent", "text": "unrelated alert"}},
    ])

    class Socket:
        def __enter__(self):
            events.append("subscribed")
            return self

        def __exit__(self, *args):
            return False

        def recv(self, timeout):
            assert timeout > 0
            if "ready" not in events:
                events.append("ready")
                return json.dumps({"type": "ready", "last_id": 4})
            assert events[-1] == "injected"
            return json.dumps(next(replies, {"type": "message", "message": {"id": 7, "role": "agent", "text": nonce[0]}}))

    nonce = []

    def respond(request):
        if request.url.path == "/harness/health":
            return httpx.Response(200, json={"llm": provider})
        assert events == ["subscribed", "ready"]
        assert request.headers["X-Aom-Token"] == "secret"
        payload = json.loads(request.content)
        assert payload["user_id"] == "u_17"
        nonce.append(payload["sentences"][0]["text"].split()[4][:-1])
        events.append("injected")
        return httpx.Response(200, json={"failures": 0})

    client = httpx.Client(transport=httpx.MockTransport(respond))
    monkeypatch.setattr(live_check.httpx, "Client", lambda **kwargs: client)
    monkeypatch.setattr(live_check, "connect", lambda *args, **kwargs: Socket())
    assert live_check.check("https://example.test", {}, user_id="u_17", aom_token="secret") == "PASS"


def test_live_check_rejects_configuration_without_real_provider(monkeypatch):
    client = httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(200, json={"llm": "none"})))
    monkeypatch.setattr(live_check.httpx, "Client", lambda **kwargs: client)
    assert live_check.check("https://example.test", {}, user_id="u_17", aom_token="secret").startswith("FAIL health llm")
