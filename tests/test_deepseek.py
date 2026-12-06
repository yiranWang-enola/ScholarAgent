import json
from functools import partial

import httpx

import config
import llm
from agents.planner import PlanOutput


def test_deepseek_factory_uses_named_tools_and_streams_chat(monkeypatch):
    requests = []

    def respond(request):
        assert request.url.path == "/chat/completions"
        assert request.headers["authorization"] == "Bearer transport-fixture"
        payload = json.loads(request.content)
        requests.append(payload)
        common = {"id": "chatcmpl-fixture", "model": "deepseek-flash", "created": 1}
        if payload.get("stream"):
            events = [
                {**common, "object": "chat.completion.chunk",
                 "choices": [{"index": 0, "delta": delta, "finish_reason": None}]}
                for delta in ({"reasoning_content": "internal"}, {"content": "first"}, {"content": " second"})
            ]
            wire = "".join(f"data: {json.dumps(event)}\n\n" for event in events)
            return httpx.Response(
                200, headers={"Content-Type": "text/event-stream"}, content=wire + "data: [DONE]\n\n",
            )

        return httpx.Response(200, json={
            **common, "object": "chat.completion", "choices": [{
                "index": 0, "finish_reason": "tool_calls",
                "message": {"role": "assistant", "tool_calls": [{
                    "id": "call_fixture", "type": "function", "function": {
                        "name": "PlanOutput", "arguments": '{"subquestions":["问题"],"rationale":"理由"}',
                    },
                }]},
            }],
        })

    monkeypatch.setattr(config, "DEEPSEEK_API_KEY", "transport-fixture")
    monkeypatch.setattr(config, "DEEPSEEK_MODEL", "deepseek-flash")
    monkeypatch.setattr(config, "DEEPSEEK_BASE_URL", "https://example.test")
    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        monkeypatch.setattr(llm, "DeepSeekChat", partial(llm.DeepSeekChat, http_client=client))
        model = llm.get_reasoning_llm("DeepSeek")
        assert model.with_structured_output(PlanOutput).invoke("Plan").subquestions == ["问题"]
        assert "".join(str(chunk.text) for chunk in model.stream("Draft")) == "first second"
    assert requests[0]["tool_choice"]["function"]["name"] == "PlanOutput"
    assert "response_format" not in requests[0]
    assert requests[1]["stream"] is True
    assert all(request["thinking"] == {"type": "disabled"} for request in requests)
