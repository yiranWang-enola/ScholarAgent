"""Run small, explicitly selected live checks for the configured providers."""

import argparse
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

from langgraph.graph import START, StateGraph

import config
import memory
from agents.super_agent import ResearchStrategy
from agents.writer import writer_node
from llm import get_reasoning_llm
from state import ResearchState


def verify_deepseek() -> None:
    model = get_reasoning_llm("DeepSeek", temperature=0)
    strategy = model.with_structured_output(ResearchStrategy).invoke([
        ("system", "Return the research strategy for a simple academic overview."),
        ("human", "介绍检索增强生成。"),
    ])
    if not isinstance(strategy, ResearchStrategy):
        raise TypeError("未获得有效的研究策略。")
    print(f"DeepSeek 结构化输出通过，模式 {strategy.research_mode}。", flush=True)

    graph = StateGraph(ResearchState).add_node("writer", writer_node).add_edge(START, "writer").compile()
    started = perf_counter()
    first_delta = None
    fragments = 0
    completed = False
    for mode, event in graph.stream({
        "query": "用不超过 200 字概述检索增强生成的证据检索过程",
        "reasoning_provider": "DeepSeek",
        "sources": [{
            "title": "检索增强生成验收样例",
            "summary": "检索模块从文档索引取出相关证据，生成模块依据证据回答问题。",
            "url": "https://arxiv.org/abs/2005.11401",
            "source_type": "arxiv",
            "trust_score": 9,
        }],
    }, stream_mode=["custom", "updates"]):
        if mode == "custom" and event["kind"] == "report_delta":
            fragments += 1
            if first_delta is None:
                first_delta = perf_counter() - started
                print(f"首个正文片段 {first_delta:.2f} 秒。", flush=True)
        if mode == "updates":
            report = event.get("writer", {})
            completed = report.get("report_complete", False) and "## References" in report.get("final_report", "")
    if not completed or fragments < 2:
        raise RuntimeError(f"Writer 仅收到 {fragments} 个正文片段或报告未完成。")
    print(f"{config.DEEPSEEK_MODEL} 共 {fragments} 个正文片段，报告完成 {perf_counter() - started:.2f} 秒。")


def verify_embeddings() -> None:
    if not config.MEMORY_ENABLED:
        raise RuntimeError("请先启用 MEMORY_ENABLED。")
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix="tmp-live-check-", dir=config.DATA_DIR) as directory:
        config.HISTORY_FILE = Path(directory) / "history.json"
        config.MEMORY_VECTOR_DB_DIR = Path(directory) / "vectors"
        warnings = []
        target = memory.save_session(
            "RAG 技术在长文档问答中的应用", "Quick", "test", [], [],
            "# 长文档问答\n\n## Detailed Analysis\n"
            "先把材料分成段落并建立索引，再检索与提问相关的片段供模型参考，让回答能引用原文证据。",
            index_errors=warnings,
        )
        memory.save_session(
            "锂离子电池的循环寿命", "Quick", "test", [], [],
            "材料的电化学稳定性和反复充放电次数会影响电池容量衰减。", index_errors=warnings,
        )
        memory.save_session(
            "潮汐对海岸侵蚀的影响", "Quick", "test", [], [],
            "海水周期性涨落，长时间冲刷海岸并搬运沉积物。", index_errors=warnings,
        )
        if warnings:
            raise RuntimeError(warnings[0])
        status = memory.get_memory_status()
        hits, message = memory.search_memory("检索增强生成如何帮助大模型理解篇幅很长的文本？")
        if not hits or hits[0]["session_id"] != target:
            raise RuntimeError(f"改写问题未将目标报告排在首位。{message}")
        print(f"{status['Embedding 后端']} / {status['Embedding 模型']} 中文改写查询命中 Top 1。")
        for number, item in enumerate(hits, start=1):
            print(f"  {number}. {item['query']}（余弦距离 {item['distance']:.3f}）")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("check", choices=("deepseek", "embedding"))
    args = parser.parse_args()
    check = verify_deepseek if args.check == "deepseek" else verify_embeddings
    try:
        check()
    except (RuntimeError, TypeError) as exc:
        print(f"验收未通过。{exc}")
        return 1
    except Exception as exc:  # noqa: BLE001 - Service responses may contain credentials.
        print(f"验收未通过。服务调用失败（{type(exc).__name__}）。")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
