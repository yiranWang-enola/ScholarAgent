from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from httpx import Request, Response
from langchain_core.messages import AIMessageChunk
from openai import BadRequestError
from streamlit.testing.v1 import AppTest

import config
import graph
import llm
import memory
from app import _report_to_pdf_bytes
from tools import arxiv, search
from tools.credibility import score_source
from tools.pdf_loader import extract_pdf_text

APP_PATH = str(Path(__file__).resolve().parents[1] / "app.py")


def test_search_adapters_and_credibility(monkeypatch):
    web = Mock()
    web.__enter__ = Mock(return_value=web)
    web.__exit__ = Mock(return_value=False)
    web.text.return_value = [{"title": "RAG", "href": "https://www.nature.com/example", "body": "RAG evidence"}]
    monkeypatch.setattr(search, "DDGS", Mock(return_value=web))
    result = search.web_search("RAG", 2)
    web.text.assert_called_once_with("RAG", max_results=2)
    assert score_source("RAG", result[0])["trust_score"] > 8

    client = Mock()
    client.results.return_value = [
        SimpleNamespace(title="Paper", entry_id="https://arxiv.org/abs/2005.11401",
                        summary="Abstract\ntext", authors=[], doi=None, published=datetime(2020, 1, 1, tzinfo=UTC)),
    ]
    monkeypatch.setattr(arxiv.arxiv, "Client", Mock(return_value=client))
    assert arxiv.arxiv_search("RAG")[0]["snippet"] == "Abstract text"
    assert client.results.call_args.args[0].query == "RAG"


def test_pdf_export_upload_roundtrip():
    pdf = _report_to_pdf_bytes("# Research Report\n\nFindings [1]\n## References")
    assert pdf.startswith(b"%PDF-")
    parsed = extract_pdf_text(pdf)
    assert "Findings [1]" in parsed and "## References" in parsed


def _button(app, text):
    return next(button for button in app.button if button.label == text)


def test_workbench_review_history_and_downloads(workbench_services, monkeypatch):
    query, edit, writer_llm = workbench_services
    monkeypatch.setattr(llm, "local_summary_available", lambda: True)
    app = AppTest.from_file(APP_PATH, default_timeout=30).run()
    assert not app.exception
    assert any("智研科研工作台" in element.proto.body for element in app.get("html"))
    app.text_area[0].set_value(query).run()
    _button(app, "开始研究").click().run()
    assert app.session_state.pending_run["interrupt"].value["phase"] == "initial"
    assert app.session_state.pending_run["progress"]["phase"] == "review"
    assert _button(app, "开始研究").disabled
    _button(app, "确认并继续").click().run()
    assert "缺少实验评价" in app.session_state.pending_run["interrupt"].value["gaps"]
    app.text_area[1].set_value(edit)
    _button(app, "确认并继续").click().run()
    assert not app.exception
    assert app.session_state.pending_run is None
    assert edit in app.session_state.active_result["executed_questions"]
    progress = app.session_state.result_run["progress"]
    assert progress["phase"] == "done"
    assert progress["round"] == 2 and progress["tasks"][edit] == "done"
    assert progress["stations"]["writer"] == "done"
    assert any(edit in item for item in app.session_state.result_run["log"])
    assert memory.load_all_sessions()[0]["query"] == query
    writer_llm.stream.assert_called_once()
    assert [node.proto.label for node in app.get("download_button")] == ["下载 Markdown", "下载 PDF"]

    # Exercise the persisted history and the follow-up entry point.
    app.run()
    _button(app, "查看报告").click().run()
    assert app.session_state.active_result["final_report"].startswith("# Research Report: ")
    app.text_input[0].set_value("研究中还可以改进哪些评价指标？").run()
    _button(app, "继续研究").click().run()
    assert app.session_state.pending_run["result"]["previous_context"]
    assert app.session_state.pending_run["result"]["memory_hits"]
    assert app.session_state.pending_run["result"]["local_model"] == "qwen2.5:7b"
    _button(app, "结束本次研究").click().run()
    _button(app, "删除记录").click().run()
    assert not memory.load_all_sessions()
    assert app.session_state.active_result is None


@pytest.mark.parametrize("available", [True, False])
def test_workbench_only_shows_configured_and_installed_models(monkeypatch, tmp_path, available):
    monkeypatch.setattr(config, "HISTORY_FILE", tmp_path / "history.json")
    monkeypatch.setattr(config, "OPENAI_API_KEY", "")
    monkeypatch.setattr(config, "AGNES_API_KEY", "")
    monkeypatch.setattr(config, "DEEPSEEK_API_KEY", "fixture")
    monkeypatch.setattr(llm, "local_summary_available", lambda: available)

    app = AppTest.from_file(APP_PATH).run()
    assert not app.exception
    assert not app.selectbox
    displayed = {element.value for element in app.caption}
    assert f"推理模型 · DeepSeek · {config.DEEPSEEK_MODEL}" in displayed
    assert ("资料摘要 · qwen2.5:7b" in displayed) is available
    assert ("资料摘要 · 使用检索结果的原始摘要" in displayed) is not available


def test_followup_writer_failure_can_retry_without_research(workbench_services, monkeypatch):
    _, edit, writer_llm = workbench_services
    monkeypatch.setattr(llm, "local_summary_available", lambda: True)
    research = Mock(wraps=graph.researcher_node)
    monkeypatch.setattr(graph, "researcher_node", research)
    failure = BadRequestError(
        "Upstream rejected the request.",
        response=Response(400, request=Request("POST", "https://example.test/chat/completions")),
        body={"code": "invalid_request"},
    )
    writer_llm.stream.side_effect = [failure, [AIMessageChunk(content="## Executive Summary\n已生成追问报告。")]]
    original_report = "# 已有报告\nOriginal study."
    original_id = memory.save_session(
        "已有研究", "Quick", "qwen2.5:7b", ["已有问题"], [], original_report,
    )

    app = AppTest.from_file(APP_PATH, default_timeout=30).run()
    _button(app, "查看报告").click().run()
    assert app.session_state.active_result["final_report"] == original_report
    assert any(item.value == original_report for item in app.markdown)
    app.toggle[0].set_value(False).run()
    app.text_input[0].set_value(edit).run()
    _button(app, "继续研究").click().run()
    assert not app.exception
    assert not app.session_state.active_result["report_complete"]
    assert "HTTP 400" in app.session_state.active_result["final_report"]
    assert memory.get_session(original_id)["report"] == original_report
    assert research.call_count > 0
    calls_before_retry = research.call_count

    _button(app, "用已有证据重新生成报告").click().run()
    assert not app.exception
    assert app.session_state.active_result["report_complete"]
    assert memory.get_session(original_id)["report"] == original_report
    followup_id = app.session_state.active_session_id
    assert followup_id != original_id
    saved = memory.get_session(followup_id)
    assert saved["parent_session_id"] == original_id and "已生成追问报告" in saved["report"]
    assert len(memory.load_all_sessions()) == 2
    assert any(item.value == "共 2 份报告" for item in app.caption)
    assert research.call_count == calls_before_retry
    assert writer_llm.stream.call_count == 2
