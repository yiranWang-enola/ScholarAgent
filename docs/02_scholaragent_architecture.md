# ScholarAgent 系统架构

## 模块与边界

| 处理方式 | 模块与职责 |
| --- | --- |
| 复用 | Web/arXiv 检索、PDF 提取、可信度评分、Critic 评估、确定性 Reflector、编号参考文献 |
| 扩展 | Graph 与 ResearchState 负责路由、审核和预算。Planner 接收策略和记忆。Researcher 接收源开关。Writer 发出正文增量 |
| 新增 | SuperAgent 结构化分类与分派，计划审核节点，记忆检索节点，ChromaDB 向量索引 |
| 整合 | Streamlit 保留原工作台、历史、跟进与下载能力，以 `thread_id` 驱动同一个图执行段 |

```mermaid
flowchart LR
    U[Streamlit 工作台] --> S[SuperAgent 主智能体]
    S -->|策略允许| M[MemoryRetrieval 子智能体]
    M --> C[(ChromaDB)]
    M --> P[Planner 子智能体]
    S --> P
    S --> A[审核和检索分派]
    P --> A
    A -->|Send 并行| R[Researcher 子智能体]
    R --> T[Web · arXiv · Ollama 摘要]
    R --> Q[Critic 子智能体]
    Q --> F[Reflector 控制节点]
    F --> S
    S --> W[Writer 子智能体]
    W -->|正文增量| U
    U --> J[(JSON 历史)]
    J --> C
    A -.-> K[(进程内检查点)]
```

## 单次执行与暂停恢复

```mermaid
sequenceDiagram
    actor U as 用户
    participant S as Streamlit
    participant G as LangGraph / SuperAgent
    participant R as Researcher / Critic
    participant W as Writer
    U->>S: 启动研究
    S->>G: initial_state + thread_id
    G-->>S: interrupt 初始计划
    U->>S: 编辑并确认
    S->>G: Command(resume=修订后的问题)
    G->>R: Send 分派修订问题
    R-->>G: 证据、充分性和缺口
    opt 有缺口且预算允许
        G-->>S: interrupt 补充计划
        U->>S: 编辑并确认
        S->>G: Command(resume=补充问题)
        G->>R: Send 分派新问题
    end
    G->>W: 证据、已执行计划及评估
    W-->>S: stream() 正文增量
    W-->>S: final_report + References
    S->>S: 保存 JSON 并同步向量索引
```

## 实施决策

- 主智能体的模型输出包含模式、复杂度、策略与来源开关。代码根据开关派生实际子智能体集合，使用深度配置限制单轮数量、补查次数和总任务数。Reflector 以 Critic 的反馈作确定性判断，由主智能体按结果分派。
- `interrupt()` 前只计算审核载荷。同一浏览器会话使用独立线程 ID，进程重启会清除检查点。历史 JSON 与向量库持续留在磁盘。
- 单次执行消费 LangGraph 的 `updates` 和 `custom`。Writer 从模型增量取正文，通过专用自定义事件通道传输。模型失败保留能用的正文和代码生成参考列表。
- 向量库作为 JSON 的派生索引。报告切块、稳定 ID、会话版本校验与历史重建用于处理重复写入、索引落后和删除。Embedding 服务失效时继续使用现有 JSON。
