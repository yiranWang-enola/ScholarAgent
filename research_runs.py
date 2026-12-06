"""Run the existing research graph independently of the web presentation."""

from copy import deepcopy
from threading import RLock, Thread
from time import monotonic
from uuid import uuid4

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

import config
import memory
from agents.plan_review import validate_plan
from agents.writer import writer_node
from graph import build_graph, initial_state
from workbench_state import AGENT_LABELS, record_progress


class Run:
    def __init__(self, initial, parent_id):
        self.id = uuid4().hex
        self.session_id = str(uuid4())
        self.parent_id = parent_id
        self.config = {"configurable": {"thread_id": self.id}, "recursion_limit": 40}
        self.lock = RLock()
        self.updated = monotonic()
        self.progress = {"phase": "running", "stations": {}}
        self.result = initial
        self.review = None
        self.events = []
        self.preview = ""
        self.error = ""
        self.notices = []
        self.saved = False
        self.retryable = False

    def snapshot(self):
        with self.lock:
            self.updated = monotonic()
            return {
                "id": self.id, "query": self.result["query"], "progress": deepcopy(self.progress),
                "review": deepcopy(self.review), "events": self.events.copy(), "preview": self.preview,
                "error": self.error, "notices": self.notices.copy(), "retryable": self.retryable,
                "saved_id": self.session_id if self.saved else None,
                "result": {key: self.result[key] for key in (
                    "final_report", "sources", "plan", "plan_rationale", "executed_questions", "errors", "critique",
                    "memory_hits", "memory_status", "strategy",
                ) if key in self.result},
            }

    def writer_event(self, event):
        if event["kind"] == "report_start":
            self.progress["stations"]["writer"] = "running"
            self.events.append(AGENT_LABELS["writer"])
        self.preview += event["text"]

    def graph_event(self, mode, event):
        with self.lock:
            if mode == "updates":
                strategy = (event.get("super_agent") or {}).get("strategy")
                if strategy:
                    self.events.append(strategy["research_strategy"])
                    if not strategy["use_memory"]:
                        self.progress["stations"]["memory_retrieval"] = "skip"
                    if not (strategy["use_web_search"] or strategy["use_arxiv_search"]):
                        self.progress["stations"]["researcher"] = "skip"
                return
            kind = event["kind"]
            record_progress({"progress": self.progress}, event)
            if kind in {"report_start", "report_delta"}:
                self.writer_event(event)
            elif kind == "node_started":
                question = event.get("question")
                label = AGENT_LABELS[event["node"]]
                self.events.append(f"{label} · {question}" if question else label)
            elif kind == "dispatch":
                self.events.append(f"第 {event['round']} 轮分派了 {len(event['questions'])} 项检索任务")


class ResearchRuns:
    def __init__(self):
        self.lock = RLock()
        self.runs = {}
        self.workflow = build_graph(checkpointer=InMemorySaver())

    def get(self, run_id):
        with self.lock:
            return self.runs.get(run_id)

    def start(self, query, depth, provider, pdf_text, review, parent_id=None):
        previous = ""
        if parent_id:
            parent = memory.get_session(parent_id)
            if parent is None:
                raise ValueError("找不到要追问的报告。")
            previous = memory.summarize_for_followup(parent)
            depth = parent["depth"]
            if parent.get("reasoning_provider") in config.configured_reasoning_providers():
                provider = parent["reasoning_provider"]
        state = initial_state(query, depth, config.DEFAULT_LOCAL_MODEL, provider, pdf_text, previous, review)
        run = Run(state, parent_id)
        with self.lock:
            expired = [key for key, value in self.runs.items() if value.progress["phase"] != "running"
                       and monotonic() - value.updated > 3 * 3600]
            for key in expired:
                self.workflow.checkpointer.delete_thread(key)
                del self.runs[key]
            self.runs[run.id] = run
        Thread(target=self._execute, args=(run, state), daemon=True).start()
        return run

    def decide(self, run, decision):
        with run.lock:
            if run.progress["phase"] != "review":
                raise ValueError("当前没有等待确认的研究计划。")
            if decision.get("skip") is not True:
                decision = {"questions": validate_plan(decision.get("questions"), run.review["limit"])}
            run.progress["phase"] = "running"
            run.review = None
        Thread(target=self._execute, args=(run, Command(resume=decision)), daemon=True).start()

    def cancel(self, run):
        with run.lock:
            if run.progress["phase"] != "review":
                raise ValueError("只能结束等待审核的研究。")
            self.workflow.checkpointer.delete_thread(run.id)
            run.review = None
            run.progress["phase"] = "cancelled"

    def _execute(self, run, state):
        try:
            for mode, event in self.workflow.stream(state, run.config, stream_mode=["custom", "updates"]):
                run.graph_event(mode, event)
            snapshot = self.workflow.get_state(run.config)
            pending = next(iter(snapshot.interrupts), None)
            if pending:
                with run.lock:
                    run.result = snapshot.values
                    run.review = pending.value
                    run.progress["phase"] = "review"
                return
            self.workflow.checkpointer.delete_thread(run.id)
            if not snapshot.values.get("final_report"):
                raise RuntimeError("工作流未返回报告")
            self._finish(run, snapshot.values)
        except Exception:  # noqa: BLE001 - Preserve status and prevent a stuck UI.
            self.workflow.checkpointer.delete_thread(run.id)
            self._fail(run, "研究执行中断。可重新发起研究。")

    @staticmethod
    def _fail(run, message):
        with run.lock:
            run.error = message
            run.progress["phase"] = "failed"
            for name, status in run.progress["stations"].items():
                if status == "running":
                    run.progress["stations"][name] = "failed"

    def _finish(self, run, result):
        finished = bool(result.get("report_complete"))
        if not finished:
            with run.lock:
                run.result = result
                run.retryable = True
            self._fail(run, "报告写作未完成，已保留证据。")
            return
        with run.lock:
            run.result = result
        try:
            memory.save_session(
                result["query"], result["depth"], result["local_model"],
                result.get("executed_questions") or result.get("plan", []),
                result.get("sources", []), result["final_report"], session_id=run.session_id,
                reasoning_provider=result["reasoning_provider"], parent_session_id=run.parent_id,
                index_errors=run.notices,
            )
        except OSError:
            with run.lock:
                run.retryable = True
            self._fail(run, "报告已生成，暂时无法写入历史。")
            return
        with run.lock:
            run.saved = True
            run.retryable = False
            run.progress["phase"] = run.progress["stations"]["writer"] = "done"

    def retry(self, run, provider):
        with run.lock:
            if not run.retryable or run.progress["phase"] != "failed":
                raise ValueError("当前没有可重试的报告写作。")
            run.progress["phase"] = "running"
            run.progress["stations"]["writer"] = "running"
            run.preview = run.error = ""
            state = {**run.result, "reasoning_provider": provider}
        Thread(target=self._retry_worker, args=(run, state), daemon=True).start()

    def _retry_worker(self, run, state):
        try:
            if not state.get("report_complete"):
                def emit(event):
                    with run.lock:
                        run.writer_event(event)

                update = writer_node(state, writer=emit)
                retained = [item for item in state.get("errors", []) if not item.startswith("报告生成未完成")]
                state = {**state, **update, "errors": retained + update.get("errors", [])}
            self._finish(run, state)
        except Exception:  # noqa: BLE001 - Recovery should leave the UI able to retry.
            self._fail(run, "使用已有证据重新生成时发生错误。")
