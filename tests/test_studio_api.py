from time import monotonic, sleep

from starlette.testclient import TestClient

import memory
import server
from report_export import report_to_pdf_bytes
from research_runs import ResearchRuns
from tools.pdf_loader import extract_pdf_text


def wait_for(client, run_id, phase):
    deadline = monotonic() + 8
    while monotonic() < deadline:
        response = client.get("/api/runs/" + run_id)
        assert response.status_code == 200
        run = response.json()
        if run["progress"]["phase"] == phase:
            return run
        if run["progress"]["phase"] == "failed":
            raise AssertionError(run["error"])
        sleep(0.025)
    raise AssertionError(f"Missing phase {phase}")


def test_independent_workbench_keeps_real_workflow_and_original_report_text(workbench_services, monkeypatch):
    query, edit, _ = workbench_services
    monkeypatch.setattr(server, "RUNS", ResearchRuns())
    with TestClient(server.app) as client:
        assert '<html lang="zh-CN">' in client.get("/").text
        assert client.get("/assets/research-studio.webp").status_code == 200
        assert len(client.get("/api/settings").json()["agents"]) == 7
        document = report_to_pdf_bytes("# 测试文档\n\n中文检索样例")
        upload = client.post("/api/documents", content=document, headers={"Content-Type": "application/pdf"})
        assert upload.is_success and "中文检索样例" in upload.json()["text"]
        run_id = client.post("/api/runs", json={"query": query, "provider": "OpenAI GPT",
                                               "document": upload.json()["text"], "review": True}).json()["id"]
        initial = wait_for(client, run_id, "review")
        assert initial["progress"]["stations"]["planner"] == "done"
        assert initial["review"]["phase"] == "initial"
        assert client.post(f"/api/runs/{run_id}/review", json={"questions": [""]}).status_code == 400
        assert client.post(f"/api/runs/{run_id}/review", json={"skip": True}).is_success
        supplemental = wait_for(client, run_id, "review")
        assert supplemental["review"]["phase"] == "supplemental"
        assert client.post(f"/api/runs/{run_id}/review", json={"questions": [edit]}).is_success
        finished = wait_for(client, run_id, "done")
        assert finished["progress"]["tasks"][edit] == "done"
        assert finished["progress"]["stations"]["writer"] == "done"
        report = finished["result"]["final_report"]
        assert report.startswith("# Research Report: ") and "## References" in report
        pdf = client.post("/api/export/pdf", json={"report": report})
        assert pdf.is_success and "长文档问答" in extract_pdf_text(pdf.content)

        history_id = finished["saved_id"]
        assert client.get(f"/api/history/{history_id}").json()["final_report"] == report
        child = client.post("/api/runs", json={"query": edit, "parent_id": history_id, "review": False})
        assert child.is_success
        followup = wait_for(client, child.json()["id"], "done")
        assert memory.get_session(followup["saved_id"])["parent_session_id"] == history_id
        assert memory.get_session(history_id)["report"] == report
        assert len(client.get("/api/history").json()) == 2

        original = "# Research Report: Open data\n\n## Executive Summary\nThis English text remains unchanged."
        old_id = memory.save_session("Open data", "Quick", "qwen2.5:7b", [], [], original)
        historic = client.get(f"/api/history/{old_id}").json()
        assert historic["final_report"] == original
        assert "<h2>Executive Summary</h2>" in historic["report_html"]
        english_pdf = client.post("/api/export/pdf", json={"report": original})
        assert english_pdf.is_success and "This English text remains unchanged." in extract_pdf_text(english_pdf.content)
