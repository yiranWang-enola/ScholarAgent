"""Local HTTP API and static delivery for the full-screen research studio."""

from urllib.parse import urlsplit

import uvicorn
from markdown_it import MarkdownIt
from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.middleware import Middleware
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.responses import FileResponse, JSONResponse, Response
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

import config
import memory
from llm import local_summary_available
from report_export import report_to_pdf_bytes
from research_runs import ResearchRuns
from tools.papers import evidence_scope
from tools.pdf_loader import extract_pdf_text
from workbench_state import AGENTS

STATIC = config.PROJECT_ROOT / "static"
MARKDOWN = MarkdownIt("commonmark", {"html": False}).enable("table")
RUNS = ResearchRuns()
PDF_LIMIT = 200 * 1024 * 1024


def failure(message, code=400):
    return JSONResponse({"error": message}, status_code=code)


async def json_input(request):
    origin = request.headers.get("origin")
    if origin and urlsplit(origin).netloc != request.headers.get("host"):
        raise ValueError("请求来源与本机工作台不一致。")
    if request.headers.get("content-type", "").split(";", 1)[0] != "application/json":
        raise ValueError("请求格式无效。")
    body = await request.body()
    if len(body) > 240_000:
        raise ValueError("请求内容过长。")
    payload = await request.json()
    if isinstance(payload, dict):
        return payload
    raise TypeError("请求格式无效。")


def home(_):
    return FileResponse(STATIC / "index.html")


def health(_):
    return JSONResponse({"status": "就绪"})


def model_settings(_):
    providers = config.configured_reasoning_providers()
    return JSONResponse({
        "providers": [{"name": name, "model": getattr(config, config.REASONING_ENV_PREFIX[name] + "_MODEL")}
                      for name in providers],
        "provider": config.DEFAULT_REASONING_PROVIDER,
        "summary": config.DEFAULT_LOCAL_MODEL if local_summary_available() else "使用原始摘要",
        "agents": [{"id": key, "name": name, "job": job, "x": x, "y": y}
                   for key, (name, job, x, y) in AGENTS.items()],
    })


async def upload(request):
    origin = request.headers.get("origin")
    if origin and urlsplit(origin).netloc != request.headers.get("host"):
        return failure("请求来源与本机工作台不一致。", 403)
    if request.headers.get("content-type", "").split(";", 1)[0] != "application/pdf":
        return failure("请选择 PDF 文件。")
    content = bytearray()
    async for chunk in request.stream():
        if len(content) + len(chunk) > PDF_LIMIT:
            return failure("PDF 超过 200 MB。", 413)
        content.extend(chunk)
    try:
        text = await run_in_threadpool(extract_pdf_text, bytes(content))
    except Exception:  # noqa: BLE001 - PDF parsing errors are user-facing.
        return failure("无法读取该 PDF。请确认文件未损坏或加密。")
    return JSONResponse({"text": text, "length": len(text)})


def selected_provider(data):
    providers = config.configured_reasoning_providers()
    provider = data.get("provider") or config.DEFAULT_REASONING_PROVIDER
    if not providers:
        raise ValueError("请先配置推理模型。")
    if provider not in providers:
        provider = providers[0]
    return provider


async def create_run(request):
    try:
        data = await json_input(request)
        query = data.get("query")
        depth = data.get("depth", "Standard")
        document = data.get("document", "")
        if not isinstance(query, str) or not 0 < len(query.strip()) <= 5000:
            return failure("请输入 1 至 5000 个字符的研究问题。")
        if not isinstance(depth, str) or depth not in config.DEPTH_PRESETS:
            return failure("请选择有效的研究深度。")
        if not isinstance(document, str) or len(document) > 20_000:
            return failure("参考文档内容无效。")
        parent = data.get("parent_id")
        if parent is not None and not isinstance(parent, str):
            return failure("追问报告编号无效。")
        run = await run_in_threadpool(RUNS.start, query.strip(), depth, selected_provider(data),
                                      document, data.get("review", True) is True, parent)
    except (ValueError, TypeError) as exc:
        return failure(str(exc))
    return JSONResponse({"id": run.id}, status_code=201)


def run_status(request):
    run = RUNS.get(request.path_params["run_id"])
    if not run:
        return failure("这次研究已失效。已保存的报告仍可在历史中查看。", 404)
    data = run.snapshot()
    result = data["result"]
    if "sources" in result:
        result["sources"] = localized_sources(result["sources"])
    report = result.get("final_report") or data["preview"]
    if report:
        result["report_html"] = MARKDOWN.render(report)
    return JSONResponse(data, headers={"Cache-Control": "no-store"})


async def run_action(request):
    run = RUNS.get(request.path_params["run_id"])
    if not run:
        return failure("找不到这次研究。", 404)
    action = request.path_params["action"]
    try:
        data = await json_input(request)
        if action == "review":
            RUNS.decide(run, data)
        elif action == "cancel":
            RUNS.cancel(run)
        elif action == "retry":
            RUNS.retry(run, selected_provider(data))
        else:
            return failure("操作不存在。", 404)
    except (ValueError, TypeError) as exc:
        return failure(str(exc))
    return JSONResponse({"status": "已接收"})


def list_history(_):
    keys = ("id", "query", "timestamp", "depth", "parent_session_id")
    return JSONResponse([{key: entry.get(key) for key in keys} for entry in reversed(memory.load_all_sessions())])


def localized_sources(sources):
    return [{**source, "evidence_scope": evidence_scope(source)} for source in sources]


def open_history(request):
    entry = memory.get_session(request.path_params["session_id"])
    if not entry:
        return failure("找不到此历史报告。", 404)
    view = {key: entry[key] for key in ("id", "query", "sources", "plan") if key in entry}
    view["sources"] = localized_sources(view.get("sources", []))
    report = entry["report"]
    view["final_report"] = report
    view["report_html"] = MARKDOWN.render(report)
    return JSONResponse(view, headers={"Cache-Control": "no-store"})


async def remove_history(request):
    session_id = request.path_params["session_id"]
    try:
        await json_input(request)
    except (ValueError, TypeError) as exc:
        return failure(str(exc))
    if not memory.get_session(session_id):
        return failure("找不到此历史报告。", 404)
    warning = await run_in_threadpool(memory.delete_session, session_id)
    return JSONResponse({"warning": warning})


def index_status(_):
    return JSONResponse(memory.get_memory_status())


async def rebuild_index(request):
    try:
        await json_input(request)
    except (ValueError, TypeError) as exc:
        return failure(str(exc))
    done, total, warning = await run_in_threadpool(memory.reindex_history)
    return JSONResponse({"message": f"已索引 {done} / {total} 份报告。", "warning": warning})


async def export_pdf(request):
    try:
        data = await json_input(request)
        report = data.get("report")
        if not isinstance(report, str) or not report.strip():
            return failure("需要报告内容才能导出。")
        output = await run_in_threadpool(report_to_pdf_bytes, report)
    except (OSError, RuntimeError, TypeError, ValueError):
        return failure("暂时无法导出 PDF。可先下载 Markdown。")
    return Response(output, media_type="application/pdf",
                    headers={"Content-Disposition": "attachment; filename=research-report.pdf"})


app = Starlette(routes=[
    Route("/", home), Route("/api/health", health), Route("/api/settings", model_settings),
    Route("/api/documents", upload, methods=["POST"]), Route("/api/runs", create_run, methods=["POST"]),
    Route("/api/runs/{run_id}", run_status), Route("/api/runs/{run_id}/{action}", run_action, methods=["POST"]),
    Route("/api/history", list_history), Route("/api/history/{session_id}", open_history),
    Route("/api/history/{session_id}/delete", remove_history, methods=["POST"]),
    Route("/api/index", index_status), Route("/api/index/rebuild", rebuild_index, methods=["POST"]),
    Route("/api/export/pdf", export_pdf, methods=["POST"]),
    Mount("/assets", app=StaticFiles(directory=STATIC)),
], middleware=[Middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost", "testserver"])])


if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=8521)
