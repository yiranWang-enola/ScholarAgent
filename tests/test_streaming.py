import json
from unittest.mock import Mock

import httpx
from langchain_core.messages import AIMessageChunk
from langchain_openai import ChatOpenAI
from langgraph.graph import START, StateGraph

from agents import writer
from state import ResearchState


def test_writer_streams_only_text_once_and_appends_references(monkeypatch):
    llm = Mock()
    llm.stream.return_value = iter([
        AIMessageChunk(content=[{"type": "reasoning", "reasoning": "internal"}]),
        AIMessageChunk(content="## Executive Summary\nThe source"),
        AIMessageChunk(content=[{"type": "text", "text": " supports this claim [1]."}]),
    ])
    monkeypatch.setattr(writer, "get_reasoning_llm", Mock(return_value=llm))
    graph = StateGraph(ResearchState).add_node("writer", writer.writer_node).add_edge(START, "writer").compile()
    stream = graph.stream({
        "query": "RAG",
        "sources": [{"title": "Source", "url": "https://arxiv.org/abs/1", "trust_score": 8}],
    }, stream_mode=["custom", "updates"])
    assert next(stream)[1] == {"kind": "report_start", "text": "# Research Report: RAG\n\n"}
    assert next(stream) == ("custom", {"kind": "report_delta", "text": "## Executive Summary\nThe source"})
    assert next(stream) == ("custom", {"kind": "report_delta", "text": " supports this claim [1]."})
    kind, update = next(stream)
    assert kind == "updates"
    report = update["writer"]["final_report"]
    assert "The source supports this claim [1]." in report and "internal" not in report
    assert "## References\n1. [Source](https://arxiv.org/abs/1) - trust 8/10 (web)" in report
    assert list(stream) == []
    llm.stream.assert_called_once()
    llm.invoke.assert_not_called()


def test_writer_keeps_partial_report_when_stream_fails(monkeypatch):
    def fragments(*_args):
        yield AIMessageChunk(content="已找到证据 [1]。")
        raise ConnectionError()

    llm = Mock()
    llm.stream.side_effect = fragments
    monkeypatch.setattr(writer, "get_reasoning_llm", Mock(return_value=llm))
    result = writer.writer_node({"query": "RAG"})
    assert "已找到证据" in result["final_report"]
    assert "## References" in result["final_report"]
    assert result["errors"] and not result["report_complete"]
    llm.invoke.assert_not_called()


def test_writer_handles_openai_sse_chunks(monkeypatch):
    requests = []

    def answer(request):
        requests.append(json.loads(request.content))
        fragments = ["## Executive Summary\n第一段", "流式正文。"]
        events = [{
            "id": "chatcmpl-fixture", "model": "fixture", "created": 1, "object": "chat.completion.chunk",
            "choices": [{"index": 0, "delta": {"content": part}, "finish_reason": None}],
        } for part in fragments]
        wire = "".join(f"data: {json.dumps(event)}\n\n" for event in events) + "data: [DONE]\n\n"
        return httpx.Response(200, headers={"Content-Type": "text/event-stream"}, content=wire)

    with httpx.Client(transport=httpx.MockTransport(answer)) as client:
        llm = ChatOpenAI(model="fixture", api_key="fixture", base_url="https://example.test/v1", http_client=client)
        monkeypatch.setattr(writer, "get_reasoning_llm", Mock(return_value=llm))
        graph = StateGraph(ResearchState).add_node("writer", writer.writer_node).add_edge(START, "writer").compile()
        events = list(graph.stream({"query": "RAG"}, stream_mode=["custom", "updates"]))

    assert len(requests) == 1 and requests[0]["stream"] is True
    deltas = [event["text"] for mode, event in events if mode == "custom" and event["kind"] == "report_delta"]
    assert deltas == ["## Executive Summary\n第一段", "流式正文。"]
    assert "第一段流式正文。" in events[-1][1]["writer"]["final_report"]
