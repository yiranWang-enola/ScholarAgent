"""Shared labels, staging positions, and real workflow progress."""

AGENTS = {
    "super_agent": ("主智能体", "制定研究策略", 50, 42),
    "memory_retrieval": ("记忆管理员", "召回历史研究", 21, 45),
    "planner": ("计划员", "拆解研究问题", 80, 45),
    "researcher": ("文献研究员", "检索相关证据", 17, 74),
    "critic": ("证据评审员", "核查证据质量", 38, 71),
    "reflector": ("复核员", "决定是否补查", 62, 70),
    "writer": ("报告撰写员", "撰写研究报告", 85, 75),
}

AGENT_LABELS = {key: f"{name} · {job}" for key, (name, job, _, _) in AGENTS.items()}
AGENT_NAMES = {key: data[0] for key, data in AGENTS.items()}
STATUS_LABELS = {"idle": "待命", "running": "进行中", "done": "已完成", "skip": "未启用", "failed": "未完成"}


def record_progress(run: dict, event: dict) -> bool:
    """Update the illustrated scene only for changes in actual execution."""
    progress = run.setdefault("progress", {})
    stations = progress.setdefault("stations", {})
    kind = event["kind"]
    if kind == "dispatch":
        progress.update(round=event["round"], tasks=dict.fromkeys(event["questions"], "idle"))
        stations["researcher"] = "idle"
        return True
    if kind not in {"node_started", "node_finished"}:
        return False
    node = event["node"]
    if node not in AGENTS:
        return False
    state = "running" if kind == "node_started" else "done"
    if node == "researcher" and event.get("question") is not None:
        tasks = progress.setdefault("tasks", {})
        tasks[event["question"]] = state
        state = "done" if all(item == "done" for item in tasks.values()) else "running"
    stations[node] = state
    return True
