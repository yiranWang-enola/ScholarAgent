# 原项目源码审计

审计基线为上游 `main` 的提交 `b313b1db9194a211c9ca12c92a92cfd065ec573f`。工作区最初仅含 `plan.md`，没有 Git 元数据或本地分支。Git HTTPS 克隆失败后，通过 GitHub API 按提交和文件路径取得源码。原版副本保留在本地临时目录用于对照测试。上游 `ARCHITECTURE.md` 引用的是较早提交，以下结论以取得的源码为准。[上游提交](https://github.com/pypi-ahmad/multi-agent-research-assistant/tree/b313b1db9194a211c9ca12c92a92cfd065ec573f)

| 源码入口 | 实际行为 | 改造取舍 |
| --- | --- | --- |
| `app.py` 的 `run_research`、`main` | 消费 `updates` 事件，自行归并状态。上传 PDF 作为证据，支持历史回载、同会话追问和 Markdown/PDF 导出 | 继续用 Streamlit。以检查点读取真实状态，增加计划、报告流和记忆面板 |
| `graph.py` 的 `build_graph`、`state.py` | Planner → Send 并行 Researcher → Critic → Reflector。Reflector 路由到补查或 Writer，无检查点。结果、步数与错误由 reducer 归并 | 复用节点与并行归并，增加主智能体、审核和分派预算 |
| `agents/planner.py` 的 `planner_node` | Pydantic 输出子问题和拆分理由。读取上传 PDF 摘要、追问上下文，按深度生成计划 | 增加策略与语义记忆上下文，保留拆分职责 |
| `agents/researcher.py` 的 `researcher_node` | 每个分支固定查询 Web 和 arXiv，再用 Ollama 摘要。失败回退到原摘要 | 根据主智能体开关选择检索源 |
| `agents/critic.py`、`agents/reflector.py` | Critic 按 URL 去重和打分，以结构化模型判断充分性、冲突和跑题来源。Reflector 检查缺口和计数，确定性补查 | 原有自动补查继续使用。补查前加入审核，并在实际分派处裁剪预算 |
| `agents/writer.py` 的 `writer_node` | 模型通过 `invoke()` 一次返回正文。代码使用相同来源顺序构造提示和 References | 单次调用 `stream()`，保留报告章节和来源编号 |
| `config.py`、`llm.py` | dotenv 读取 OpenAI/Agnes 凭据，Ollama 仅做摘要。按 Quick/Standard/Deep 配置检索数和迭代次数 | 增加向量配置，复用模型工厂 |
| `memory.py` | `data/history.json` 按会话 ID 覆盖保存。追问截取原报告前 2,000 字符 | 保持 JSON 及公共接口，新增独立向量索引和重建入口 |
| `tools/search.py`、`arxiv.py`、`pdf_loader.py`、`credibility.py` | 返回统一来源字典。PDF 提取上限 20,000 字符，可信度按域权重、词重叠与时效计算 | 保留实现，回归测试适配真实调用边界 |

源码显示 Planner/Critic 的模型构造位于异常处理之外，缺少 API Key 时可提前退出。原先的步数判断在一批并行搜索结束后执行，一批较多子问题时可能超过预算。PDF 使用 Latin-1 内置字体，中文会被替换，且多行排版需显式恢复左边距。以上列入改造范围。

`LICENSE` 为 MIT，版权归 Ahmad Mujtaba（2026），按上游字节保留。项目依赖声明要求 Python 3.11+，当前工作机提供 Python 3.14.2。快照中无测试目录及 CI 工作流。原版副本通过 `compileall`、Streamlit 首页组件测试和 HTTP 健康检查。审计时未发现已配置的推理 API 凭据或 Ollama 可执行程序。
