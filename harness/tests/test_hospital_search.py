import json
from datetime import date
from functools import partial

import httpx
import pytest
from openai import AsyncOpenAI

from harness import hospital_search
from harness.hospital_search import SearchUnavailable, search_clinics
from test_hospital_tools import CLINIC
from test_turn import SETTINGS


@pytest.mark.parametrize("mode", ["valid", "invalid_json", "invalid_clinic", "incomplete", "api_error"])
async def test_responses_search_request_and_output_validation(monkeypatch, mode):
    requests = []

    def respond(request):
        requests.append(json.loads(request.content))
        if mode == "api_error":
            return httpx.Response(500, json={"error": {"message": "secret-from-provider", "type": "server_error"}})
        text = json.dumps({"clinics": [CLINIC.model_dump()]})
        if mode == "invalid_json":
            text = "not JSON"
        if mode == "invalid_clinic":
            text = json.dumps({"clinics": [{**CLINIC.model_dump(), "phone": ""}]})
        return httpx.Response(200, json={
            "id": "resp_test", "object": "response", "created_at": 0, "model": "test-search-model",
            "status": "incomplete" if mode == "incomplete" else "completed",
            "output": [{"type": "message", "id": "msg_test", "role": "assistant", "status": "completed",
                        "content": [{"type": "output_text", "text": text, "annotations": []}]}],
        })

    monkeypatch.setenv("OPENAI_API_KEY", "test-not-a-real-key")
    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        monkeypatch.setattr(hospital_search, "AsyncOpenAI", partial(AsyncOpenAI, http_client=client))
        settings = SETTINGS.model_copy(update={"search_model": "test-search-model"})
        if mode == "valid":
            assert await search_clinics("서울 종로구", "정형외과", "발목", date(2026, 12, 2), settings=settings) == [CLINIC]
        else:
            with pytest.raises(SearchUnavailable) as caught:
                await search_clinics("서울 종로구", "정형외과", "발목", date(2026, 12, 2), settings=settings)
            assert "secret-from-provider" not in str(caught.value)
    assert len(requests) == 1
    assert requests[0]["tools"] == [{"type": "web_search"}]
    assert requests[0]["tool_choice"] == "required" and requests[0]["model"] == "test-search-model"
    assert json.loads(requests[0]["input"])["weekday"] == "수요일"
