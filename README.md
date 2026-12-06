# ScholarAgent 智研

基于多智能体协作的交互式科研助手。输入科研问题后，SuperAgent 选择研究策略和证据渠道。用户可以在首轮和补查前编辑问题，查看执行日志、实时报告、证据及相关历史片段。

此项目基于 Ahmad Mujtaba 的 [Multi-Agent Research Assistant](https://github.com/pypi-ahmad/multi-agent-research-assistant)，保留原项目的 [MIT 许可证与版权](LICENSE)。

## 启动

需要 Python 3.11+、[uv](https://docs.astral.sh/uv/)、一个可用的 OpenAI 兼容推理端点。Ollama 为来源摘要及向量记忆提供本地模型。

```powershell
uv sync --locked --extra local-embedding
Copy-Item .env.example .env
```

编辑 `.env`，配置 `DEEPSEEK_API_KEY`、`OPENAI_API_KEY` 或 `AGNES_API_KEY` 中一个。工作台只展示已配置的推理服务。安装并启动 [Ollama](https://ollama.com/) 后，使用下面的命令安装本地摘要模型。已下载的便携版和模型可按下方说明直接启动。

```powershell
ollama pull qwen2.5:7b
uv run --locked --no-dev --extra local-embedding python -m server
```

浏览器打开 [本地工作台](http://localhost:8521)。Windows 可以直接运行 `launch.cmd`，首次生成的 `.env` 仍需填写。macOS 和 Linux 使用 `cp .env.example .env`。如果 Ollama 摘要不可用，Researcher 使用原始来源摘要。若暂不使用向量功能，设置 `MEMORY_ENABLED=false`。

如果在 Windows 使用项目内的 Ollama 便携版，从项目根目录运行以下命令，Ollama 会从项目内的模型目录加载已下载的模型。保持该终端运行，再启动 ScholarAgent。

```powershell
$env:OLLAMA_HOST = "127.0.0.1:11434"
$env:OLLAMA_MODELS = Join-Path (Get-Location) "data\ollama-models"
.\data\ollama-runtime\ollama.exe serve
```

| 配置 | 默认 | 用途 |
| --- | --- | --- |
| `OLLAMA_BASE_URL` | `http://localhost:11434` | 本地摘要和 Embedding 服务 |
| `MEMORY_ENABLED` | `true` | 向量检索和索引开关 |
| `MEMORY_EMBEDDING_BACKEND` | `fastembed` | 本地 CPU 后端 `fastembed` 或独立的 Ollama Embedding 服务 |
| `MEMORY_EMBEDDING_MODEL` | 按后端选择 | Ollama 为 `bge-m3`，FastEmbed 为 `BAAI/bge-small-zh-v1.5`。更改后在侧边栏重新索引 |
| `MEMORY_MODEL_CACHE_DIR` | `data/embedding-models` | FastEmbed 中文模型的本地缓存 |
| `MEMORY_VECTOR_DB_DIR` | `data/vectors` | ChromaDB 持久化目录 |
| `MEMORY_TOP_K` | `4` | 历史报告片段上限 |
| `PDF_FONT_PATH` | 自动查找系统字体 | 指定支持中文的 TTF/OTF 字体。缺少合适字体时，Markdown 可保留所有文字 |

研究历史保存在 `data/history.json`，旧历史可以直接加载。同一标签页刷新可恢复进行中的任务，服务重启会清除尚未保存的执行与审核状态。默认数据目录按本地单服务进程使用。上传 PDF 的摘要、历史片段等研究上下文可能被发送给选择的推理提供商。

### DeepSeek 与本地中文向量

在项目的 `.env` 中填入 DeepSeek 控制台生成的 Key。下面的占位值需在本地替换。

```dotenv
DEEPSEEK_API_KEY=在本机填入真实密钥
DEEPSEEK_BASE_URL=https://api.deepseek.com
DEEPSEEK_MODEL=deepseek-flash
MEMORY_ENABLED=true
MEMORY_EMBEDDING_BACKEND=fastembed
MEMORY_EMBEDDING_MODEL=BAAI/bge-small-zh-v1.5
```

```powershell
uv sync --locked --extra local-embedding
uv run --locked --extra local-embedding python -m tools.verify_live embedding
uv run --locked --extra local-embedding python -m tools.verify_live deepseek
uv run --locked --no-dev --extra local-embedding python -m server
```

DeepSeek 负责主智能体、规划、评估与报告。默认关闭思考模式以使用命名工具实现结构化输出，并缩短可见正文的等待时间。`deepseek` 验收使用公开题目，依次发出一个结构化请求和一个流式请求，输出首个正文片段时间、片段数和总耗时，产生少量 API 用量。保留 DeepSeek 默认官方地址，使用第三方兼容服务时需确认该服务支持命名工具和流式 Chat Completions。[DeepSeek API 文档](https://api-docs.deepseek.com/api/create-chat-completion/) · [思考模式](https://api-docs.deepseek.com/guides/thinking_mode/)

FastEmbed 首次下载后在本机 CPU 生成向量，无需 Ollama 服务。验收命令使用临时 JSON 与 ChromaDB，检查改写后的中文问题是否在无关报告中召回 Top 1。切换后端或模型后，在侧边栏点击“重新索引历史报告”，为当前模型建立索引。使用 FastEmbed 时，请用上面的带 `--extra local-embedding` 的命令启动。[FastEmbed 支持的模型](https://qdrant.github.io/fastembed/examples/Supported_Models/)

## 与原版的功能对比

| 功能 | 原版 | ScholarAgent |
| --- | --- | --- |
| 智能体协作 | Planner 直接启动并行检索，固定调用 Web 和 arXiv | SuperAgent 给出结构化策略，启用所需检索源与记忆子智能体，控制预算 |
| 报告 | 实时节点进度，整篇完成后展示 | Writer 的模型正文片段实时显示，完成后追加编号参考文献 |
| 缺口补查 | Critic 与 Reflector 自动驱动 | 保留原循环，初始或补充计划可原地暂停、编辑、恢复 |
| 历史 | JSON 保存、加载、删除与追问 | 保留 JSON，ChromaDB 以余弦距离检索历史片段，提供来源追溯和历史重建 |
| 工作台 | Streamlit、PDF 上传、可信度评分、双格式导出 | 中文界面、真实分派日志、研究轮次和记忆来源，保留上述工具 |

## 全屏科研工作台

浏览器使用独立中文页面和本机 HTTP 接口。主画面展示七个卡通工位，点击工位可查看当前职责、检索任务和执行记录。新建研究、审核、历史和报告通过侧面板操作。点击顶部「全屏」可进入浏览器全屏。

科研报告使用原有的章节和具名参考文献。可在研究问题中指定报告语言。历史报告与 Markdown、PDF 导出保留报告的原文。

## 论文原文与证据质量

学术检索使用 Crossref 和 arXiv，也会用网页和公开存档补充证据。推理模型为子问题生成学术检索式，服务不可用时使用本地 Qwen 生成关键词。具名方法和论文可分开检索。候选记录按题名、作者和摘要与实际检索式的匹配程度筛选。「证据来源」显示实际检索式和已取得的资料，有公开正文时展示页码或小节。

Critic 在文献综述中按子问题判断证据能否支持所需结论。内容充足的论文摘要、公开正文和可靠资料均可用于写作。只有 DOI 或题名的记录可在证据面板查看，关键问题缺少支撑时按研究深度设置补查。历史研究列出本地已保存的全部报告，追问会生成一份独立的报告并关联原报告。

## 演示与验收

1. 以“研究 RAG 技术在长文档问答中的应用。”开始研究，选择 `Standard` 或 `Deep`。
2. 审核首轮计划。若 Critic 发现实验评价不足，在补充计划中加入“比较不同 RAG 方法在长文档问答中的实验评价指标。”，继续执行后核对真实分派日志。
3. 观察 Writer 正文增量及最终 References，分别下载 Markdown 和 PDF。
4. 另起一轮问“检索增强生成如何帮助大模型理解长文本？”，检查记忆出处和原始报告。

```powershell
uv run --locked python -m pytest -q
uv run --locked ruff check .
```

- [源码审计](docs/01_original_project_audit.md)
- [总体架构图与执行流程图](docs/02_scholaragent_architecture.md)
- [创新点和答辩讲稿](docs/03_innovation_design.md)
- [功能验收与执行证据](docs/04_functional_acceptance.md)
- [浏览器演示录像](docs/scholaragent-demo.mp4)（外部服务使用测试夹具）
- [逐阶段开发日志](docs/05_development_log.md)
