"""ScholarAgent's Streamlit workbench."""

from collections import Counter
from datetime import datetime
from uuid import uuid4

import streamlit as st
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

import config
import memory
from agents.plan_review import validate_plan
from agents.writer import writer_node
from graph import build_graph, initial_state
from llm import local_summary_available
from report_export import report_to_pdf_bytes as _report_to_pdf_bytes
from tools.papers import EVIDENCE_LABELS, evidence_scope
from tools.pdf_loader import extract_pdf_text
from workbench_state import AGENT_LABELS, record_progress
from workbench_view import load_styles, render_stage

MODES = {"overview": "概念概览", "general": "综合研究", "literature_review": "文献综述", "followup": "延续研究"}
DEPTH_LABELS = {"Quick": "快速", "Standard": "标准", "Deep": "深入"}
STRATEGY_AGENTS = {
    "Planner": "计划员", "MemoryRetrieval": "记忆管理员", "Researcher": "文献研究员",
    "Critic": "证据评审员", "Writer": "报告撰写员",
}


def _store_result(run, result) -> None:
    session_id = None
    if result.get("report_complete"):
        session_id = memory.save_session(
            result["query"], result["depth"], result["local_model"],
            result.get("executed_questions") or result.get("plan", []),
            result.get("sources", []), result["final_report"], session_id=run["session_id"],
            reasoning_provider=result["reasoning_provider"], parent_session_id=run.get("parent_session_id"),
            index_errors=run["notices"],
        )
    run["result"] = result
    st.session_state.active_session_id = session_id
    st.session_state.active_result = result
    st.session_state.result_run = run
    st.session_state.pending_run = None


def _execute(graph_input, run, scene) -> None:
    graph = st.session_state.workflow
    preview = st.empty()
    report = ""
    progress = run["progress"]
    progress["phase"] = "running"
    render_stage(scene, run)
    with st.status("正在执行研究", expanded=True) as status:
        try:
            for mode, event in graph.stream(graph_input, run["config"], stream_mode=["custom", "updates"]):
                if mode == "updates":
                    strategy = (event.get("super_agent") or {}).get("strategy")
                    if strategy:
                        status.write(strategy["research_strategy"])
                        stations = progress["stations"]
                        if not strategy["use_memory"]:
                            stations["memory_retrieval"] = "skip"
                        if not (strategy["use_arxiv_search"] or strategy["use_web_search"]):
                            stations["researcher"] = "skip"
                        render_stage(scene, run)
                    finished_report = (event.get("writer") or {}).get("final_report")
                    if finished_report:
                        preview.markdown(finished_report)
                        progress["stations"]["writer"] = "done" if event["writer"].get("report_complete") else "failed"
                        render_stage(scene, run)
                    continue
                kind = event["kind"]
                if record_progress(run, event):
                    render_stage(scene, run)
                if kind in {"report_start", "report_delta"}:
                    if kind == "report_start":
                        label = AGENT_LABELS["writer"]
                        status.update(label=label)
                        run["log"].append(label)
                        status.write(label)
                        progress["stations"]["writer"] = "running"
                        render_stage(scene, run)
                    report += event["text"]
                    preview.markdown(report)
                elif kind == "node_started":
                    label = AGENT_LABELS[event["node"]]
                    status.update(label=label)
                    if event["question"]:
                        label += f"｜{event['question']}"
                    run["log"].append(label)
                    status.write(label)
                elif kind == "dispatch":
                    label = f"第 {event['round']} 轮分派｜" + "；".join(event["questions"])
                    run["log"].append(label)
                    status.write(label)

            snapshot = graph.get_state(run["config"])
            result = run["result"] = snapshot.values
            run["interrupt"] = next(iter(snapshot.interrupts), None)
            if run["interrupt"]:
                progress["phase"] = "review"
                render_stage(scene, run)
                label = f"第 {run['interrupt'].value['round']} 轮等待审核"
                run["log"].append(label)
                status.update(label=label, state="complete", expanded=False)
                return

            if not result.get("final_report"):
                raise RuntimeError("工作流结束时未产生报告。")
            _store_result(run, result)
            completed = result.get("report_complete")
            progress["phase"] = "done" if completed else "failed"
            render_stage(scene, run)
            label = "报告已生成" if completed else "报告生成未完成"
            status.update(label=label, state="complete" if completed else "error", expanded=False)
        except Exception as exc:  # noqa: BLE001
            st.session_state.pending_run = None
            st.session_state.run_error = f"工作流停止（{type(exc).__name__}）。"
            progress["phase"] = "failed"
            for node, state in progress["stations"].items():
                if state == "running":
                    progress["stations"][node] = "failed"
            render_stage(scene, run)
            status.update(label="研究执行失败", state="error")
        finally:
            if st.session_state.pending_run is None:
                graph.checkpointer.delete_thread(run["config"]["configurable"]["thread_id"])
                preview.empty()


def _start(query, depth, local_model, provider, pdf_text, review, scene, *, previous_context="", parent_session_id=None):
    run = {
        "config": {"configurable": {"thread_id": uuid4().hex}, "recursion_limit": 40},
        "session_id": str(uuid4()),
        "parent_session_id": parent_session_id,
        "log": [],
        "notices": [],
        "progress": {"stations": {}},
    }
    st.session_state.pending_run = run
    st.session_state.scene_run = run
    _execute(initial_state(query, depth, local_model, provider, pdf_text, previous_context, review), run, scene)


def _retry_report(run, provider, scene) -> None:
    previous_result = run["result"]
    retry_state = {**previous_result, "reasoning_provider": provider}
    preview = st.empty()
    fragments = []
    progress = run["progress"]
    progress["phase"] = "running"
    progress["stations"]["writer"] = "running"
    render_stage(scene, run)

    def display(event):
        fragments.append(event["text"])
        preview.markdown("".join(fragments))

    with st.status("使用已有证据重新生成报告", expanded=False) as status:
        try:
            update = writer_node(retry_state, writer=display)
            prior_warnings = [
                error for error in previous_result.get("errors", [])
                if not error.startswith(("Writer 生成未完成", "报告生成未完成"))
            ]
            result = {**retry_state, **update, "errors": prior_warnings + update.get("errors", [])}
            _store_result(run, result)
            run["log"].append("报告撰写员 · 使用已有证据重新生成报告")
            progress["phase"] = progress["stations"]["writer"] = "done" if result["report_complete"] else "failed"
            if not result["report_complete"]:
                status.update(label="报告生成仍未完成", state="error")
        except OSError:
            progress["phase"] = progress["stations"]["writer"] = "failed"
            st.session_state.run_error = "无法保存报告。请检查历史记录目录权限后重试。"
            status.update(label="报告保存失败", state="error")
        finally:
            render_stage(scene, run)
            preview.empty()


def _review(run, scene):
    current = run["interrupt"]
    payload = current.value
    st.subheader("研究计划编辑")
    phase = "初始计划" if payload["phase"] == "initial" else f"第 {payload['round']} 轮补充计划"
    st.markdown(f"**{phase}**")
    if payload["gaps"]:
        st.write("证据评审发现的缺口")
        for gap in payload["gaps"]:
            st.markdown(f"- {gap}")
    with st.form(f"review_{current.id}"):
        plan_text = st.text_area(
            "研究问题列表", value="\n".join(payload["suggested"]), height=150,
            help=f"每行一个问题，可增删、改写和排序。本轮最多 {payload['limit']} 个。",
        )
        confirm, skip = st.columns(2)
        accepted = confirm.form_submit_button("确认并继续", type="primary")
        skipped = skip.form_submit_button("跳过编辑并采用推荐计划")
    if accepted or skipped:
        try:
            resume = {"skip": True} if skipped else {
                "questions": validate_plan(plan_text.splitlines(), payload["limit"]),
            }
        except ValueError as exc:
            st.warning(str(exc))
        else:
            _execute(Command(resume=resume), run, scene)
            st.rerun()


def _execution_center(run):
    if not run:
        return
    result = run.get("result", {})
    strategy = result.get("strategy", {})
    with st.expander("智能体执行中心", expanded=bool(run.get("interrupt"))):
        if strategy:
            st.write("**" + MODES[strategy["research_mode"]] + "** · " + strategy["research_strategy"])
            st.caption(" → ".join(STRATEGY_AGENTS.get(agent, agent) for agent in strategy["selected_agents"]))
            channels = [label for key, label in (("use_web_search", "网页"), ("use_arxiv_search", "学术索引")) if strategy[key]]
            st.caption(f"检索渠道 {' / '.join(channels) or '上传文档'} · 已执行 {result.get('step_count', 0)} / {result['max_steps']} 个检索任务")
        for line in run["log"]:
            st.text(line)
        for notice in run["notices"]:
            st.warning(notice)


def _memory_results(result):
    with st.expander("科研记忆", expanded=bool(result.get("memory_hits"))):
        if result.get("memory_status"):
            st.write(result["memory_status"])
        elif result.get("strategy"):
            st.caption("本次策略未调用历史记忆检索。")
        for hit in result.get("memory_hits", []):
            st.markdown(f"**{hit['title']}**")
            st.write(f"原始研究问题 · {hit['query']}")
            st.caption(f"{hit['timestamp'][:10]} · 余弦距离 {hit['distance']:.3f} · 会话 {hit['session_id']}")
            st.write(hit["content"])
            original = memory.get_session(hit["session_id"])
            if original and st.checkbox("查看原始报告", key=f"origin_{hit['memory_id']}"):
                st.markdown(original["report"])


def _render_result(result):
    st.subheader("科研报告")
    report_tab, sources_tab, plan_tab, critique_tab = st.tabs(["报告正文", "证据来源", "研究计划", "评审反馈"])
    with report_tab:
        report = result["final_report"]
        st.markdown(report)
        md, pdf = st.columns(2)
        md.download_button("下载 Markdown", report, "科研报告.md", mime="text/markdown")
        try:
            pdf.download_button("下载 PDF", _report_to_pdf_bytes(report), "科研报告.pdf", mime="application/pdf")
        except Exception as exc:  # noqa: BLE001
            pdf.warning(f"PDF 导出失败（{type(exc).__name__}）。可下载 Markdown。")
    with sources_tab:
        sources = result.get("sources", [])
        if not sources:
            st.info("本次研究没有可展示的来源。")
        for source in sources:
            with st.expander(f"{source.get('title', '未命名')} · 可信度 {source.get('trust_score', 0)}/10"):
                st.write(source.get("summary", source.get("snippet", "")))
                identifier = f"评审来源 [{source['critic_index']}] · " if source.get("critic_index") else ""
                st.caption(identifier + EVIDENCE_LABELS[evidence_scope(source)])
                if source.get("evidence_text"):
                    st.markdown("**用于报告的原文摘录**")
                    st.write(source["evidence_text"])
                st.caption(
                    f"权威性 {source.get('authority', 0)}"
                    f" · 相关性 {source.get('relevance', 0)} · 时效性 {source.get('recency', 0)}"
                )
                if source.get("url", "").startswith(("http://", "https://")):
                    st.link_button("打开来源", source["url"])
                if source.get("pdf_url", "").startswith("https://"):
                    st.link_button("打开论文 PDF", source["pdf_url"])
                if source.get("doi"):
                    st.caption(f"DOI {source['doi']}")
                if source.get("search_query"):
                    st.caption(f"学术检索词 · {source['search_query']}")
    with plan_tab:
        if result.get("plan_rationale"):
            st.write(result["plan_rationale"])
        for index, question in enumerate(result.get("executed_questions") or result.get("plan", []), 1):
            st.markdown(f"{index}. {question}")
    with critique_tab:
        critique = result.get("critique", {})
        counts = Counter(evidence_scope(source) for source in result.get("sources", []))
        if counts:
            coverage = " · ".join(f"{label} {counts[scope]}" for scope, label in EVIDENCE_LABELS.items() if counts[scope])
            st.caption(f"入选来源 · {coverage}")
        st.write(critique.get("notes", ""))
        for label, key in (("研究缺口", "gaps"), ("证据分歧", "conflicting_info")):
            if critique.get(key):
                st.markdown(f"**{label}**")
                for item in critique[key]:
                    st.markdown(f"- {item}")
        for warning in result.get("errors", []):
            st.warning(warning)


def _history(locked):
    with st.sidebar:
        st.header("历史研究")
        sessions = memory.load_all_sessions()
        st.caption(f"共 {len(sessions)} 份报告")
        for session in reversed(sessions):
            sid = session["id"]
            date = datetime.fromisoformat(session["timestamp"]).astimezone().strftime("%Y-%m-%d %H:%M")
            with st.expander(f"{session['query'][:42]} · {date}"):
                kind = "追问 · " if session.get("parent_session_id") else ""
                st.caption(kind + DEPTH_LABELS.get(session["depth"], session["depth"]))
                if st.button("查看报告", key=f"load_{sid}", disabled=locked):
                    st.session_state.active_result = {**session, "final_report": session["report"]}
                    st.session_state.active_session_id = sid
                    st.session_state.result_run = None
                    st.session_state.scene_run = None
                    st.rerun()
                if st.button("删除记录", key=f"delete_{sid}", disabled=locked):
                    warning = memory.delete_session(sid)
                    if warning:
                        st.session_state.history_notice = warning
                    if st.session_state.active_session_id == sid:
                        st.session_state.active_result = None
                        st.session_state.active_session_id = None
                        st.session_state.result_run = None
                        st.session_state.scene_run = None
                    st.rerun()
        with st.expander("向量索引"):
            if st.button("检查索引", disabled=locked):
                st.write(memory.get_memory_status())
            if st.button("重新索引历史报告", disabled=locked):
                indexed, total, warning = memory.reindex_history()
                if warning:
                    st.warning(warning)
                st.write(f"已索引 {indexed} / {total} 个会话。")
        if st.session_state.get("history_notice"):
            st.warning(st.session_state.pop("history_notice"))


def _research_console(locked):
    st.html('<div class="lab-form-title"><h2>新建研究</h2><p>输入问题，选择研究深度并发起任务。</p></div>')
    query = st.text_area("研究问题", placeholder="例如：比较不同检索方法在长文档问答中的表现", height=108, disabled=locked)
    depth = st.radio("研究深度", list(config.DEPTH_PRESETS), index=1, horizontal=True,
                     format_func=DEPTH_LABELS.__getitem__, disabled=locked)
    providers = config.configured_reasoning_providers()
    provider = config.DEFAULT_REASONING_PROVIDER
    if providers and provider not in providers:
        provider = providers[0]
    if len(providers) > 1:
        provider = st.selectbox("推理模型", providers, index=providers.index(provider), disabled=locked)
    elif providers:
        prefix = config.REASONING_ENV_PREFIX[provider]
        st.caption(f"推理模型 · {provider} · {getattr(config, f'{prefix}_MODEL')}")
    else:
        st.warning("请在 .env 配置推理服务密钥。")

    summary_model = config.DEFAULT_LOCAL_MODEL if local_summary_available() else "使用检索结果的原始摘要"
    st.caption(f"资料摘要 · {summary_model}")
    uploaded = st.file_uploader("参考文档（PDF，可选）", type=["pdf"], disabled=locked)
    review = st.toggle("审核初始与补充计划", value=True, disabled=locked)
    pdf_text = ""
    if uploaded is not None and not locked:
        try:
            pdf_text = extract_pdf_text(uploaded.getvalue())
            st.caption(f"已提取 {len(pdf_text)} 字符。")
        except Exception as exc:  # noqa: BLE001
            st.error(f"无法读取 PDF（{type(exc).__name__}）。")
    submitted = st.button("开始研究", type="primary", width="stretch", disabled=locked or not providers or not query.strip())
    return submitted, query.strip(), depth, providers, provider, pdf_text, review


def main():
    st.set_page_config(page_title="智研科研工作台", page_icon="🔬", layout="wide")
    for key in ("active_result", "active_session_id", "pending_run", "result_run", "scene_run"):
        st.session_state.setdefault(key, None)
    if "workflow" not in st.session_state:
        st.session_state.workflow = build_graph(checkpointer=InMemorySaver())

    locked = st.session_state.pending_run is not None
    load_styles()
    _history(locked)
    st.html(
        '<header class="lab-hero"><div class="lab-brand"><span class="lab-brand-mark" aria-hidden="true">智</span>'
        '<div><h1>智研科研工作台</h1><p>研究计划、证据检索与报告撰写</p></div></div></header>'
    )
    if st.session_state.get("run_error"):
        st.error(st.session_state.pop("run_error"))
    visual, controls = st.columns([2.7, 1.05], gap="medium")
    scene = visual.empty()
    render_stage(scene, st.session_state.scene_run, saved=bool(st.session_state.active_result))
    with controls, st.container(border=True, key="research-console"):
        submitted, query, depth, providers, provider, pdf_text, review = _research_console(locked)

    if submitted:
        _start(query, depth, config.DEFAULT_LOCAL_MODEL, provider, pdf_text, review, scene)
        st.rerun()

    pending = st.session_state.pending_run
    if pending:
        if st.button("结束本次研究"):
            st.session_state.workflow.checkpointer.delete_thread(pending["config"]["configurable"]["thread_id"])
            st.session_state.pending_run = None
            pending["progress"]["phase"] = "cancelled"
            st.rerun()
        _execution_center(pending)
        _memory_results(pending["result"])
        with st.container(border=True, key="plan-review"):
            _review(pending, scene)
        if st.session_state.pending_run:
            return

    if not pending:
        _execution_center(st.session_state.result_run)
    result = st.session_state.active_result
    if result:
        if (
            st.session_state.result_run
            and not result.get("report_complete")
            and st.button("用已有证据重新生成报告", disabled=not providers)
        ):
            _retry_report(st.session_state.result_run, provider, scene)
            st.rerun()
        if not pending:
            _memory_results(result)
        _render_result(result)
        sid = st.session_state.active_session_id
        if sid:
            followup = st.text_input("继续追问")
            if st.button("继续研究", disabled=not providers or not followup.strip()):
                previous = memory.summarize_for_followup({"report": result["final_report"]})
                prior_provider = result.get("reasoning_provider")
                _start(followup.strip(), result["depth"], config.DEFAULT_LOCAL_MODEL,
                       prior_provider if prior_provider in providers else provider,
                       "", review, scene, previous_context=previous, parent_session_id=sid)
                st.rerun()


if __name__ == "__main__":
    main()
