# 功能验收记录

验收日期为 2026 年 12 月 5 日。Windows 下使用 Python 3.14.2 开发，并以 uv 锁定的 Python 3.13.15 环境完成复测。锁定安装成功，20 项自动化测试全部通过，Ruff 检查通过。本地项目运行在 8521 端口，原版运行在独立端口用于对照。

| 验收项 | 结果 | 证据 |
| --- | --- | --- |
| 原项目运行 | 通过首页及本地服务器检查 | 上游提交的独立副本通过语法编译和 Streamlit AppTest，原版服务器响应健康请求 |
| SuperAgent | 通过自动化测试 | 概览、综述、追问使用不同策略。结构化输出控制 Researcher 源调用，分派不会突破剩余预算 |
| Writer 流式报告 | 通过工作流与 SSE 传输集成测试 | 实际 OpenAI 客户端从本地测试传输读取 SSE。正文片段先于最终状态，推理文本未转发，同一个报告仅一次流式请求，中途异常时保留已生成内容与 References |
| 初始与补充计划审核 | 通过工作流及 Streamlit 测试 | 首轮暂停时检索次数为零。编辑后恢复，补查时再次暂停。独立线程没有互相污染 |
| 语义记忆 | 通过实际 ChromaDB 集成测试 | 将不同措辞的两个问题通过向量送入真实磁盘索引，检查余弦距离、匹配会话和 Planner 输入。Embedding 输出由测试夹具提供 |
| JSON 与索引一致性 | 通过自动化测试 | 更新、删除、重建，重建后无重复记录。Embedding 异常时仍能载入 JSON，且查询排除旧版本 |
| Web 检索 | 实网通过 | 使用项目保留的 DDGS 自动路由查询 RAG，返回两个结果。单独限制 DuckDuckGo 后端时未获得结果 |
| arXiv 检索 | 实网通过 | `id:2005.11401` 返回论文《Retrieval-Augmented Generation for Knowledge-Intensive NLP Tasks》 |
| 可信度、Critic、Reflector | 通过自动化测试 | 按可信度计算并保留判定，Critic 缺口触发补查，Reflector 在充分或预算限制时停止 |
| PDF、Markdown 和追问 | 通过集成测试 | PDF 导出后再从字节提取正文，Windows 黑体环境额外验证中文回读。Streamlit 中存在两个下载控件，完成后可从历史加载、继续追问并删除 |
| 真实模型接入 | 通过 DeepSeek 与 FastEmbed 补测 | DeepSeek 官方 API 返回结构化研究策略和实时报告正文。本地 FastEmbed 驱动 ChromaDB 查询，中文改写样例命中 Top 1。实测范围见下方补测记录 |

## 关键路径证据

```text
实际第 2 轮分派与 Researcher 入参：比较不同 RAG 方法在长文档问答中的实验评价指标。
```

这条日志由 `tests/test_plan_review.py` 从 Researcher 的实际调用记录读取，测试同时断言它出现在图的第 2 轮分派事件、最终报告状态和四个预算内任务中。`tests/test_regression.py` 再从 Streamlit 入口验收相同交互。

## 演示录像

[30 秒浏览器实录](scholaragent-demo.mp4) 从同一道题的原版执行开始，随后展示新版暂停补查、编辑评价问题、分派、流式报告、References、下载入口和改写问题后的来源召回。录像采用固定的模型、检索和 Embedding 测试响应，真实运行 Streamlit、LangGraph 和当前版 ChromaDB。

## 复测

```powershell
uv run --locked python -m pytest -q
uv run --locked ruff check .
```

本机系统临时路径的 pytest 目录存在 ACL 问题，实测指定了工作区内的独立测试临时目录。锁定环境的 AnyIO pytest 插件仍会产生依赖内部弃用预警。

使用 [README 中的演示步骤](../README.md#演示与验收) 可以复测完整研究流程，包括真实检索和源证据质量。

## DeepSeek 与本地中文向量补测

- `BAAI/bge-small-zh-v1.5` 已下载并完成离线复测。查询“检索增强生成如何帮助大模型理解篇幅很长的文本？”命中目标“RAG 技术在长文档问答中的应用”，在三份合成报告中排第 1，余弦距离 0.439。其余两份的距离为 0.684 和 0.723。评估使用真实模型生成向量、真实 ChromaDB 排序以及独立的临时历史库。
- DeepSeek 官方 API 实测通过。结构化研究策略返回 `overview`。`deepseek-flash` 的首个正文片段在 Writer 测试开始后 **0.20 秒**到达，共收到 **423 个正文片段**，**2.55 秒**完成整篇报告并追加 References。耗时为一次短题的 Writer 阶段实测，不含规划、检索、评估和人工审核。可使用 `python -m tools.verify_live deepseek` 复测。
- 补测后自动化套件共 21 项。配置及启动命令见 [DeepSeek 与本地中文向量](../README.md#deepseek-与本地中文向量)。
