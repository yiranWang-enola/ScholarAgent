"""The illustrated workbench and its projection of workflow events."""

from html import escape
from pathlib import Path

import streamlit as st

from workbench_state import AGENT_NAMES, AGENTS, STATUS_LABELS

STYLES = Path(__file__).with_name("workbench.css")


def load_styles() -> None:
    st.html(STYLES.read_text(encoding="utf-8"))


def render_stage(slot, run: dict | None = None, *, saved: bool = False) -> None:
    progress = (run or {}).get("progress", {})
    phase = progress.get("phase", "saved" if saved else "idle")
    stations = progress.get("stations", {})
    tasks = progress.get("tasks", {})
    completed = sum(status == "done" for status in tasks.values())
    current_round = progress.get("round", 0)
    active = [AGENT_NAMES[key] for key, value in stations.items() if value == "running"]
    messages = {
        "idle": ("等待任务", "提交研究问题后，工位会随实际流程更新。"),
        "saved": ("历史报告", "当前查看的是已保存的研究成果。"),
        "running": ("研究进行中", "、".join(active) or "正在衔接研究流程"),
        "review": ("等待你审核", "请在计划审核区确认本轮问题。"),
        "done": ("研究已完成", "报告已存入历史研究。"),
        "failed": ("研究未完成", "可在执行记录中查看原因。"),
        "cancelled": ("研究已结束", "已停止本次研究。"),
    }
    title, detail = messages[phase]
    markers = []
    for key, (name, job, x, y) in AGENTS.items():
        state = stations.get(key, "idle")
        label = STATUS_LABELS[state]
        if key == "researcher" and tasks:
            label = f"{label} {completed}/{len(tasks)}"
        markers.append(
            f'<div class="lab-marker" data-status="{state}" data-agent="{key}" style="--x:{x}%;--y:{y}%;" '
            f'aria-label="{name}，{label}" title="{job}">'
            f'<span class="lab-dot" aria-hidden="true"></span><span><b>{name}</b><small>{label}</small></span></div>'
        )
    round_label = f"第 {current_round} 轮 · 检索 {completed}/{len(tasks)} 项" if current_round else "科研协作区"
    slots = "".join(markers)
    slot.html(
        f'<div class="lab-workspace"><div class="lab-board"><span class="lab-board-icon" aria-hidden="true">◈</span>'
        '<span>智能体工位</span>'
        f'<span class="lab-round">{round_label}</span></div>'
        '<div class="lab-scene">'
        '<img src="./app/static/research-studio.webp" alt="等距插画中的七位卡通研究员及各自工位">'
        f'{slots}</div>'
        f'<div class="lab-footer" aria-live="polite" data-phase="{phase}">'
        f'<span class="lab-dot" aria-hidden="true"></span><strong>{title}</strong>'
        f'<span class="lab-detail">{escape(detail)}</span></div></div>'
    )
