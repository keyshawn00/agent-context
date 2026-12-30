# agent-context 设计文档

> 版本：v1.0.0a0（对应分支 `release/1.0-context-engine`）
> 适用读者：想深入理解本库设计、准备接入或二次开发的工程师
> 上游对照：DataAgent `datagallery-dataagent` 的 context 子系统（Apache-2.0）
> 相关文档：[接入指南](integration-nl2sql-agent.md) · [迁移矩阵](context-parity-matrix.md) · [README](../README.md)

---

## 1. 定位与设计目标

### 1.1 它是什么

agent-context 是一个 **Agent 上下文工程与轨迹管理库**，解决四类问题：

1. **记录**：把一次 Agent 运行中的用户问题、模型状态、工具调用、数据产物、最终回答组织成一张有类型的 DAG；
2. **持久化与恢复**：把当前轮轨迹、元信息、消息历史落到工作区文件，下一轮/重启后恢复并桥接历史；
3. **治理上下文窗口**：管理 LangChain 消息历史，按 token/消息数双水位选择压缩窗口，必要时用 LLM 折叠摘要或 IR 摘要替换；
4. **复用上下文知识**：基于轨迹做血缘查询、候选检索、跨轮指代消解、用户/会话记忆、可视化与数据 IR 转换。

### 1.2 它不是什么

- 不是 Agent 运行时：不负责规划、选择工具、执行 SQL、调用 LLM 厂商或驱动 LangGraph 图；
- 不是 NL2SQL Agent：`agents/nl2sql/context_recorder.py` 只提供与 DataAgent 同名的**录制器**，不含六阶段 NL2SQL 流程；
- 不是 v0.6 的事件溯源数据库 SDK：v1 主线不包含 SQLAlchemy/Alembic/PG/事件序号/心跳恢复（旧实现冻结在 git tag `v0.6.0`）；
- 不替代 LangGraph checkpointer：本库存的是**业务语义轨迹与消息**，LangGraph checkpoint 存的是图执行状态，两者职责不同。

### 1.3 设计原则

| 原则 | 含义 |
|---|---|
| **同名镜像** | 被抽取代码的相对路径、文件名、类/函数/常量、节点与边类型、JSON 字段、测试名与 DataAgent 保持一致；仅根包 `dataagent` → `agent_context`。便于对照上游、 cherry-pick 修复和降低学习成本。 |
| **运行时解耦** | 不 import DataAgent 的 `cbb`、Flex 节点、ConfigManager、LLM 厂商实现；必须保留的接缝用注入协议、轻量同名包或惰性桥接。 |
| **文件即数据库** | 单机/少量会话下，工作区 `.context/`、`.memory/` 就是持久化真相；零外部服务、可直接查看/复制/纳入版本管理。 |
| **同步、确定性** | Context 门面与图操作是同步的，进程内用锁保护；行为容易推理和测试。LLM 异步画像等少数能力保留 async 接口。 |
| **LLM 可选注入** | 不配置 LLM 时，轨迹、IR、JSON、消息序列化、规则压缩等能力全部可用；只有画像、状态推断、折叠摘要、指代改写需要模型。 |
| **重依赖 extras 化** | 核心只依赖 networkx/langchain-core/jinja2/loguru；pandas、pyvis、langgraph 按需安装。 |

---

## 2. 总体架构

### 2.1 分层视图

```
┌──────────────────────────────────────────────────────────────────────┐
│ 接入层（宿主 Agent / 示例）                                            │
│  LangGraph 节点 @record_graph_stage · NL2SQLContextRecorder          │
│  直接调用 Context API · record_message · pruner · 指代改写 hook        │
└───────────────┬──────────────────────────────────────────────────────┘
                │
┌───────────────▼──────────────────────────────────────────────────────┐
│ 门面与生命周期                                                         │
│  ContextFactory（user/session/run/sub 四元组进程内注册表）             │
│  Context（组合 facade）· ContextState（共享状态袋）· ContextInitOptions │
└───────┬───────────────┬────────────────┬─────────────────┬───────────┘
        │               │                │                 │
┌───────▼──────┐ ┌──────▼───────┐ ┌──────▼────────┐ ┌───────▼─────────┐
│ 领域模型      │ │ 图与轨迹算法  │ │ 消息与压缩     │ │ 可选上下文能力  │
│ IR 10 类      │ │ Editor       │ │ message_history│ │ 画像/记忆        │
│ IRManager     │ │ Navigator    │ │ compression    │ │ 指代改写         │
│ NODE_REGISTRY │ │ 指针/剪枝/血缘│ │ pruner         │ │ 数据 IR 转换     │
│ 修改 history  │ │ 边类型推断    │ │ record_message │ │ Todo/可视化      │
└───────┬──────┘ └──────┬───────┘ └──────┬────────┘ └───────┬─────────┘
        │               │                │                 │
┌───────▼───────────────▼────────────────▼─────────────────▼───────────┐
│ 基础设施                                                              │
│  JSON 持久化/恢复 · runtime_paths · PromptTemplate(Jinja2)           │
│  LLM 注入端口 · loguru · parsing/security/import 工具                │
└──────────────────────────────────────────────────────────────────────┘
```

### 2.2 模块地图（与 DataAgent 镜像）

| 路径（`src/agent_context/` 下） | 职责 |
|---|---|
| `core/context/context.py` | `Context` 门面、`ContextFactory`、`ContextInitOptions`、`build_context_init_options` |
| `core/context/context_state.py` | `ContextState`：图、IR、指针、计数、消息袋、任务等共享可变状态 |
| `core/context/context_ir.py` | `BaseIR`、10 类节点 dataclass、`NODE_REGISTRY`、`IRManager` |
| `core/context/trajectory_editor.py` | 注册 Query/节点、修改、删边、边类型推断、活跃指针维护 |
| `core/context/trajectory_navigator.py` | 前后继查询、活跃分支、`trim_trajectory`、血缘、文件登记、失败复盘 |
| `core/context/context_persistence.py` | 当前 run 的 node-link JSON、meta、历史 run 恢复与 `continues_to` 桥接 |
| `core/context/context_profiling.py` | 后台 LLM 画像、失败轨迹状态推断、等待异步任务 |
| `core/context/message_history.py` | LangChain 消息序列化/反序列化、清洗、文件读写、分轮统计 |
| `core/context/flex_context_formatting.py` | 消息紧凑文本化（压缩/展示用） |
| `core/context/todolist_manager.py` | pre/post FIFO 待办与 Plan 快照 |
| `core/context/utils_context_filesystem.py` | 文件路径提取、越界防护、表格/文本读取、sha256、lineage key |
| `core/context/utils_context_trajectory.py` / `context_viz.py` | pyvis DAG HTML |
| `core/context/util.py` | action/plan 匹配等纯函数 |
| `utils/compression_utils.py` | 压力检测、窗口选择、折叠/IR 压缩、重试 |
| `utils/messages_utils.py` | `record_message`、消息工厂、工具结果截断、prompt dump、cache-control 辅助 |
| `utils/runtime_paths.py` / `constants.py` / `env_utils.py` | 工作区布局、默认值、环境变量 |
| `utils/converter/` | `ir_message_consumer`（IR 摘要/候选）、`result_ir_converter`（工具结果→数据 IR）、`graph_summary`、常量 |
| `core/flex/hooks/` | `pruner`、`history_writer`、`agent_turn`、`portraiter`、`memory_indexer`、`context_reference_rewriter`、`registry` |
| `core/flex/utils/context_from_state.py` | 从 LangGraph state 四元组解析 Context |
| `core/managers/prompt_manager/` | `PromptTemplate`（Jinja2 沙箱）+ `templates/context/*.md`、`templates/planner/*.md` |
| `agents/nl2sql/context_recorder.py` | 与 DataAgent 同名的 NL2SQL 阶段录制器（ContextVar） |
| `integrations/langgraph_nl2sql.py` | 原生 LangGraph 的 `@record_graph_stage` 装饰器（新增胶水） |
| `core/framework_adapters/runtime/context.py` | ContextVar 运行时作用域（不含 openjiuwen 实现） |
| `actions/tools/context.py` | `ToolExecutionContext` 依赖注入 dataclass |

### 2.3 与 DataAgent 的接缝处理

镜像时仅替换根前缀，未搬的外部依赖通过以下方式解决：

| 原依赖 | 新实现 |
|---|---|
| `llm_manager.get_default_llm()` | `core/managers/llm_manager.py` 的可注入单例：`llm_manager.set_default_llm(model)`；未配置时只有真正调用 LLM 才报错 |
| `core/utils/performance.attribute_calls` | 同名 no-op contextmanager（可接 metrics） |
| `config/allow_paths` | 等价纯函数 + `ContextInitOptions` 显式配置 |
| `workspace.catalog` 的目录 JSON 管理 | 只保留指代过滤需要的纯函数 `is_framework_internal_artifact_path` |
| `cbb.runtime.Runtime` / `FlexState` | 轻量类型占位；hook 以 duck typing 使用 `runtime.env`、`runtime.llm(...)`、`runtime.config_manager` |
| `action_manager` 工具运行时 | 轻量包：`ParameterSchema/ToolSchema` 占位 + `ToolManager.workspace_allow_path_list` |
| `flex.utils.context_from_state` | 等价实现：从 state 取 `user/session/run/sub` 后调 `ContextFactory` |
| `resources.files("dataagent")` | 包锚改为 `agent_context`（`dataagent_package_root` 函数名保留） |

---

## 3. 核心领域模型

### 3.1 身份：四元组与 ContextFactory

一个 Context 由四个 ID 唯一确定：

```
(user_id, session_id, run_id, sub_id)
```

- `user_id`：用户；`session_id`：会话；
- `run_id`：会话内轮次（整数，通常从 0 递增）；
- `sub_id`：子 Agent 维度，`0` 为主 Agent，`>=1` 为子 Agent。

`ContextFactory` 是进程内注册表：

```python
_instances: dict[tuple[str, str, int, int], Context]
_lock: threading.Lock
```

- `get_context(...)`：加锁，存在则复用，不存在则创建；`sub_id=None` 时按实例数自动分配一个未占用编号（注意：主 Agent 首次调用应显式传 `sub_id=0`，否则在尚无实例时会抛错）。
- `release_context(user_id, session_id, run_id=None, sub_id=None)`：按维度删除匹配实例并返回数量，常用于请求结束。
- `clear_context()`：清空全部实例（测试/进程重置）。

**设计含义**：Context 的隔离边界是"用户 × 会话 × 轮次 × 子 Agent"，不是线程/请求；同一轮的多个节点共享同一对象。它**不跨进程共享**，多 worker 部署需要各自独立工作区，或未来换成 DB 后端。

### 3.2 ContextState：协作类共享的状态袋

| 字段 | 作用 |
|---|---|
| `user_id/session_id/run_id/sub_id` | 身份 |
| `node_counts` | 每类节点的 label 计数，生成 `query00000`、`action00001` 等 |
| `ir: IRManager` | 强类型 IR 对象仓库（按类型分桶） |
| `trajectory: nx.DiGraph` | 当前可见轨迹图（含从历史 run 恢复的节点/边） |
| `historical_trajectories: dict[run_id, DiGraph]` | 既往 run 的原始图快照 |
| `initial_pt` | 本轮 Query 根节点名（每轮只能注册一个 Query） |
| `session_root_pt` | 整个会话最早的 Query 根（从 run 0 恢复） |
| `current_pt: set[str]` | 当前活跃分支叶子集合；新节点的默认前驱 |
| `restored` | 历史恢复是否已执行（幂等） |
| `profiled_nodes` | 已做过 LLM 画像的节点 |
| `messages` | 少量需要随 meta 保存的会话状态（如 `pending_branch`、`_enriched_plan`、`historical_messages`） |
| `pending_tasks` | 后台画像 asyncio 任务 |
| `workspace` / `config` | 文件根目录与配置映射 |

### 3.3 IR：节点的强类型内容本体

图节点是"拓扑索引"，IR 是"领域数据"。每个图节点名形如 `Action(action00001)`，括号内是 IR label。

**BaseIR 公共字段**：

| 字段 | 说明 |
|---|---|
| `label` / `description` | 类型内唯一标签 / 描述（画像可生成） |
| `user_id/session_id/run_id` | 归属 |
| `workspace_root/config` | 运行环境（`repr=False`，不参与普通展示） |
| `created_at` | IR 对象创建时间（UTC+8；运行期字段，**不写入轨迹 JSON 的图属性**） |
| `history: dict[version, dict[attr, old_value]]` | `modify_IR` 改字段前记录旧值 |

**10 类节点及专有字段**：

| 类型 | 关键字段 | 典型来源 |
|---|---|---|
| `Query` | `query`（可被指代改写）、`additional_files`、`raw_user_query`（原始问题） | 每轮开始 |
| `Response` | `response`、`reasoning_content` | 轮末最终回答/SQL |
| `State` | `content`、`reasoning_content`、`goal`、`belief`、`action_history`、`current_status`、`available_actions`、`feedback`、`uncentainty`（上游拼写保留） | Planner AIMessage / 状态推断 |
| `Action` | `action`（工具/阶段名）、`params`、`output`、`success` | 工具调用、NL2SQL 阶段、SQL 执行轨迹 |
| `Knowledge` | `knowledge_type`、`knowledge_content` | 知识召回 |
| `Tool` | `tool_params`、`tool_returns` | 工具定义/返回 |
| `Table` | `path` | 数据表/CSV 等 |
| `Column` | `from_table`、`values`、`supplementary_schemas` | 列级 schema/画像 |
| `File` | `path`、`source` | 用户上传/生成文件 |
| `Script` | `script_content`、`script_type`、`related_data_list` | 生成的脚本 |

**类型机制**：

```python
NODE_REGISTRY = {"Query": QueryNode, ..., "Script": ScriptNode}
IRManager._nodes: dict[node_type, dict[label, BaseIR]]
```

- `IRManager.add_IR` 拒绝白名单外类型，经 `_format_IR` 用对应 dataclass 构造；
- `get_IR(label=..., node_type=...)`、`modify_IR`（先写 `history` 再 setattr）、`remove_IR`、`iter_nodes`；
- `Context.get_IR_from_node("Action(call_1)")` 用正则拆 `Type(label)` 后取 IR；
- 数据节点（`DataNode` 子类）在有 `path` 时会把源文件复制到 `.context/backup/`，JSON 中保留路径引用；`get_full_data()` 按需读全量数据，避免把大对象塞进图/JSON。

### 3.4 图模型、边与活跃分支

**节点属性**：`node_type`、`description`、`run_id`，以及注册时传入的全部业务 kwargs（与 IR 字段同名）。因此 JSON 快照中的节点属性是 IR 内容的一份"图上副本"。

**label 生成**：未显式传 `label` 时为 `<type 小写><5 位序号>`，如 `action00000`；图节点名 = `f"{node_type}({label})"`。也可显式指定（如 `record_message` 用 `tool_call_id` 作 label）。

**边类型推断**（`TrajectoryEditor.infer_edge_type`，未显式传 `edge_type` 时）：

| 条件 | 推断结果 |
|---|---|
| 目标是 `Response` | `has_response` |
| 前驱全是 `Query` 或全是 `State`，目标是 `Action` | `triggers` |
| 前驱全是 `Query` 或全是 `Action`，目标是 `State` | `has_conclusion` |
| 前驱全是 `State`，目标是 `State` | `has_conclusion` |
| 其他组合 | 抛 `ValueError("No default edge type detected...")`，调用方需显式指定 |

常见显式类型还有 `produces`（Action→数据产物）、`continues_to`（跨轮叶子→新 Query）、`has_additional_file` 等。

**指针**：

- `initial_pt`：本轮 Query；
- `current_pt`：当前活跃叶子集合。新节点注册时，前驱默认来自它；`add_pt/remove_pt` 控制是否把新节点加入/把前驱移出活跃集合；
- `get_active_branch()`、`trim_trajectory()` 基于指针/可达性得到当前有效分支，用于压缩候选、提示词与可视化；
- 历史 run 的图保存在 `historical_trajectories`，跨轮桥接边只在内存合并图中存在，不写回历史 run 的 JSON。

---

## 4. 关键流程

### 4.1 注册一个节点（双写）

```
register_node(node_type, description, predecessor_node, edge_type?, label?, **kwargs)
  ├─ 校验 initial_pt 已存在（必须先 register_query）
  ├─ 校验前驱属于当前图
  ├─ infer_edge_type(...)（或使用显式 edge_type）
  ├─ label 为空则按 node_counts 生成
  ├─ ir.add_IR(node_type, label, ..., **kwargs)     # 强类型对象
  ├─ trajectory.add_node("Type(label)", node_type=..., description=...,
  │                      run_id=..., **kwargs)      # 图属性副本
  ├─ 为每个前驱 add_edge(..., edge_type=edge)
  └─ _update_current_pointer(...)
```

`register_query` 是特化入口：写 Query IR + 图节点、设置 `initial_pt`、从问题中抽取文件路径并登记 File/Table 节点，最后尝试与上一轮历史叶子桥接。一轮只能有一个 Query。

`modify_node` 同样双写：`IRManager.modify_IR` 记录旧值到 `history`，并更新图节点属性。

### 4.2 工具消息 → 轨迹（`record_message`）

对 ReAct/工具型 NL2SQL Agent：

```
AIMessage
  ├─ 首个 AI 结论：注册 State（content、reasoning_content、可选 7 个状态空间字段）
  └─ 每个 tool_call：注册 Action(label=tool_call.id, action=工具名,
                                 params=tool_call.args, output="Pending", success=False)

ToolMessage
  └─ 按 Action(tool_call_id) 找到节点，modify_node(output=message.content,
                                                   success=(status=="success"))
```

这样无需手工解析 LLM 消息即可得到"思考状态 → 工具调用 → 返回结果"的完整链路。

### 4.3 持久化：轮末快照

`ContextPersistence.persist_to_json()`：

1. 新建空 DiGraph，只复制 `run_id == 当前 run` 的节点，以及两端都属于当前 run 的边；
2. 用 `nx.node_link_data(G, edges="edges")` 序列化，`json.dump(..., ensure_ascii=False, default=str)`；
3. 写到 `<workspace>/.context/Run{run_id}_Sub{sub_id}.json`。

顶层结构是 networkx node-link：

```json
{
  "directed": true,
  "multigraph": false,
  "graph": {},
  "nodes": [
    {"id": "Query(query00000)", "node_type": "Query", "description": "...",
     "run_id": 0, "query": "...", "additional_files": [], "raw_user_query": "..."}
  ],
  "edges": [
    {"source": "Query(query00000)", "target": "Action(action00000)", "edge_type": "triggers"}
  ]
}
```

`persist_meta_to_json()` 另写 `Run{r}_Sub{s}.meta.json`：`initial_pt`、`current_pt`、以及 `messages` 中
`pending_branch/_enriched_plan/historical_messages` 三个白名单键。

**时机**：由 Agent 在一轮结束（成功/中断/异常）时调用，或由 `NL2SQLContextRecorder.finish()` 触发；
**不是每步实时落盘**。轮次中途进程崩溃，尚未 persist 的当前 run 改动会丢失；消息审计流水
`messages_full.json` 相对更及时。v0.6 的每步事务事件存储可作为未来的可靠性后端。

**注意**：`created_at`、IR `history` 等 BaseIR 运行期字段不在图属性中，因此也不进 JSON；恢复时 IR 重新创建，
`created_at` 为恢复时刻。跨 run 排序首先比较 `run_id`，同 run 内再比较时间与 node_id。

### 4.4 历史恢复与跨轮桥接

`restore_previous_runs(user_id, session_id, current_run_id, sub_id)`：

> `run_id > 0` 时，首次 `Context.register_query()` 会在分配 Query label 前自动调用一次恢复。
> 因此推荐显式“先 restore、后 register_query”，但“先 register_query、后 restore”也不会再让
> 当前轮 Query 与历史 `Query(query00000)` 撞名。自动恢复同样受 `state.restored` 幂等保护。

1. `state.restored` 为真则直接返回（幂等）；
2. 对 `run_id in range(current_run_id)` 逐个读取 `Run{r}_Sub{s}.json`；
3. 每个节点：优先用 attrs 的 `node_type`，缺失时从 `Type(label)` 名字反解；过滤不可传入 dataclass 的键后
   `add_IR(**attrs)`，同时把原 attrs 加回图；边原样恢复；
4. 调用 `_bridge_consecutive_runs`：
   - 上一轮若有 Response，取 Response 节点作为叶子；否则只取 out-degree=0 的 Query/State/Action；
   - 用 `edge_type="continues_to"` 连到下一轮的根 Query；
5. `_set_session_root_from_history` 把 run 0 的入度 0 Query 设为 `session_root_pt`。

这使"新 run 的 Context"能看到跨轮血缘，而每个 run 的 JSON 仍保持独立、可单独迁移。

---

## 5. 消息历史与上下文压缩

### 5.1 两种"历史"不要混淆

| 数据 | 形态 | 用途 |
|---|---|---|
| **轨迹图** | IR 节点 + DAG + JSON | 记录"做过哪些动作、产物是什么、血缘如何"，供导航/指代/可视化 |
| **LangChain 消息** | `Human/AI/Tool/SystemMessage` 列表 | 真正喂给 LLM 的对话上下文，供多轮恢复与压缩 |

消息文件约定：

- `.memory/messages.json`：会话主历史，`save_messages` 全量覆写；读取时 `sanitize_messages`
  删除 SystemMessage、修复/移除孤儿 `AIMessage→ToolMessage` 配对，保证重放安全。
- `.memory/messages_full.json`：节点级审计流水，尾部重叠去重、原子写、按轮重算 token/耗时/缓存统计，
  只写不参与恢复。
- 单条消息序列化保留 `tool_calls`、`invalid_tool_calls`、`usage_metadata`
  （input/output/cache_read/cache_creation/reasoning tokens）和 `_ts` 时间戳。

### 5.2 压力模型

`compress_strategy` 默认值（`utils/constants.py`）：

| 参数 | 默认 | 含义 |
|---|---|---|
| `token_limit` | 32768 | token 预算基准；构造时 <1024 会回退默认 |
| `message_cnt` | 200 | 消息条数上限；<2 回退默认 |
| `low_water_ratio` | 0.6 | 压缩目标低水位（0,1），非法回退 0.6 |
| `max_retries` | 3 | 折叠未达低水位时的重试次数 |

`measure_compression_pressure` 使用 LangChain 的**近似 token 计数**
`count_tokens_approximately`（不是 tiktoken 精确值）：

```
message_overflow = len(messages) > 200
token_overflow   = token_count > 1.2 × 32768
```

### 5.3 窗口选择

`compression_window_selection` 决定"压缩中段、保留头尾"：

- **保头**：首条是 SystemMessage 时保留前 2 条（System + 首个 User），否则保留第 1 条；
- **保尾**：按 token/消息预算从尾部倒推保留近期消息；
- **完整性**：不拆散 AIMessage 的 tool_calls 与对应 ToolMessage 组；
- 支持 `token_reserve`（为新输出/指令预留 token），预算不足时扩大压缩范围。

### 5.4 分层压缩流程（`pruner`）

```
messages 无压力
  └─ 不改 state

仅 token 压力（消息数未超）
  ├─ 先尝试 IR 候选：把较旧 ToolMessage 按轮次替换为 IR 摘要
  │  （默认保留最近 10 轮原文，DEFAULT_IR_RECENT_TURNS=10）
  ├─ 候选 token <= 0.6 × token_limit → 接受，不调用 LLM
  └─ 否则丢弃候选，走 Fold

消息数超压（可能同时 token 超）
  └─ 跳过 IR 候选，直接 Fold

Fold（direct_fold）
  ├─ 用 prompts/context/fold_messages.md 调 LLM 把选中的旧消息蒸馏成摘要
  ├─ 摘要作为带 _folded=True / _ts 标记的 HumanMessage 回到历史
  ├─ 未达 0.6 低水位则追加 token_reserve、重新选窗，最多 max_retries 次
  └─ 压缩失败则保留原历史（不因压缩故障中断 Agent）
```

**LangGraph reducer 注意**：`MessagesState` 使用 `add_messages` 按消息 id 合并，直接给
`state["messages"]` 赋新列表不会删除旧消息。因此 pruner 返回：

```python
[RemoveMessage(id="__remove_all__"), *compressed_messages]
```

先清空再追加。接入自己的图时必须保留这一语义。

---

## 6. NL2SQL Agent 接入设计

### 6.1 两种录制粒度

| 方式 | API | 记录内容 |
|---|---|---|
| **薄阶段录制**（与 DataAgent 旧 NL2SQL 流水线一致） | `NL2SQLContextRecorder` + `record_graph_stage` | Query 根、每阶段一个 `Action(action=节点名, params={}, output="", success=True)`、最终 `Response(response=state["sql"])`；边为 `triggers`，Response 边推断为 `has_response` |
| **富过程录制** | 显式 `register_node/modify_node` 或 `record_message` | 生成的 SQL、校验错误、修复 SQL、行数/结果引用、工具入参与返回、State 推理等 |

薄录制的优势是几乎不改 Agent；代价是**业务数据内容默认不落库**。若要回答"当时为什么校验失败、执行了哪版 SQL"，
必须使用富 payload（建议 `action="sql_validation"/"sql_execution"/"sql_trace"`，大结果集写文件/Artifact，
节点只存 `rows_ref` 与 `row_count`）。

### 6.2 生命周期

```
每轮开始（图外 runner）
  ContextFactory.get_context(user, session, run, sub=0, options)
  NL2SQLContextRecorder.create(state, question, session_id, config)  # 注册 Query
  token = recorder.bind()                                            # ContextVar
  graph.invoke/ainvoke(...)
  recorder.finish(final_state, completed=True/False)                 # Response + persist_to_json
  NL2SQLContextRecorder.reset(token)
```

`record_graph_stage(name)` 装饰器在节点成功后读取 ContextVar 中的 recorder 并调用
`record_action(node_name, state)`；同步/异步节点均支持，录制异常只记日志、不阻断图。

### 6.3 并发模型

- 单进程内：Factory 有锁，Context 被同一轮的多个节点共享；同步文件 IO 量小，适合单机/少量会话。
- async 图中：同步 Context 调用会短暂阻塞事件循环；若在意，用 `await asyncio.to_thread(...)` 包裹录制/持久化。
- 多进程/多实例：进程间不共享 Factory，也不应同时写同一组 JSON；请按 worker/会话隔离 workspace，
  或后续接入共享 DB 后端（v0.6 的事件存储可作为基础）。

完整可复制示例见 [接入指南](integration-nl2sql-agent.md) 与
`examples/nl2sql_langgraph_agent/agent.py`。

---

## 7. 可选子系统

### 7.1 Todo / Plan

`TodoListManager` 维护：

- `prelist` / `postlist`：`deque(maxlen=100)`，元素 `TodoNode(name, params)`，容量满后追加失败；
- `todolist: Plan | None`：`Plan(introduction, approach, todos: list[TodoItem(title, completed)])`；
- `init_todolist()` 从 `ContextInitOptions.pre_workflow/post_workflow` 初始化；
- `append_todo/pop_todo/create_plan/update_plan/complete_current_todo` 等由 `Context` 门面转发。

### 7.2 画像与记忆

- `portraiter`：轮末保存消息，并可做用户级 `profile.json`、会话级 `snapshot.json`；
  LLM 画像默认关闭（`ENABLE_LLM_PORTRAIT` 与 state 开关双重控制），开启时通过注入 LLM 更新，
  带长度/列表裁剪归一化。
- `memory_indexer`：汇总各会话 snapshot 生成用户级 `MEMORY.md` 索引。
- `ContextProfiler`：对缺少描述的数据节点创建后台 asyncio 画像任务；`wait_pending_tasks()` 等待（上游默认 300s 超时）。
- 主目录默认仍为 `~/.dataagent`（镜像行为），可经 `runtime_paths`/参数覆盖；项目内 `.memory` 布局不变。

### 7.3 跨轮指代改写

`context_reference_rewriter` 是一个三阶段 LLM 流水线（算法主体约 1163 行）：

1. **Stage A 意图分析**：仅根据用户问题判断是否存在"刚才那个表/第一个文件/上一步结果"等指代，
   输出 JSON：是否需要改写、每个 mention 的目标类型（Table/File/Script/Action/Tool/Response/State）、
   时间语义（`recent/earliest/latest/specific`）。
2. **Stage B 候选收集**：从轨迹图筛选允许类型，过滤框架内部路径（`.memory/.context/.runtime` 等），
   按 run_id、IR `created_at`、node_id 排序；默认最多 100 个候选，`recent` 新→旧，`earliest` 旧→新。
   Windows 粗时钟导致同刻时，recent 以 node_id 倒序作为确定性兜底。
3. **Stage C 改写计划与提交**：LLM 选择候选并生成改写计划；校验目标节点/展开方式后，把节点详情
   （schema、路径、摘要等）展开进问题，更新 query 节点的 `query`，同时保留 `raw_user_query`。

依赖通过端口/辅助函数隔离：`get_context_for_flex_state`、`is_subagent`、
`is_framework_internal_artifact_path`、注入的 `runtime.llm(...)`；脱离 Flex 运行时也可在自有 hook 中调用。

### 7.4 数据 IR 转换与摘要

- `result_ir_converter`：把工具结果/DataFrame/文件/表/列/脚本登记为对应 IR 节点，处理工作区允许根、
  路径穿越防护与文件落盘；
- `ir_message_consumer`：把 IR 渲染成紧凑摘要，供压缩替换、状态推断 prompt、血缘文本与"最近读过的文件"判断；
- `graph_summary`：跨轮轨迹摘要与磁盘缓存；
- 这些能力依赖 pandas（`data` extra），不影响核心轨迹功能。

### 7.5 可视化

`show_trajectory_graph(trajectory=..., output_html=...)` 使用 pyvis 生成可交互 DAG HTML，
按节点类型着色、裁剪长标题、展示边关系。pyvis 为 `viz` extra；本地资源可能输出到当前目录的 `lib/`
（已在 `.gitignore` 忽略 `/lib/`）。

---

## 8. 配置、路径与依赖

### 8.1 ContextInitOptions

```python
@dataclass(frozen=True, slots=True)
class ContextInitOptions:
    pre_workflow: tuple[dict, ...] = ()
    post_workflow: tuple[dict, ...] = ()
    workspace: str | Path | None = None
    config: Mapping[str, Any] | None = None
```

- `workspace`：本轮文件持久化根；为空时由 `runtime_paths` 按用户/会话推导；
- `config`：主要供 `runtime_paths` 的 `WORKSPACE`/`WORKSPACE_POLICY` 与 allow-path 读取；
- `build_context_init_options(config_manager)` 保留给鸭子类型配置对象（需 `.get()`/`.get_all()`）。

### 8.2 默认工作区布局

`DEFAULT_WORKSPACE_LAYOUT`：

| 段 | 默认目录 |
|---|---|
| 会话记忆 | `.memory/` |
| 轨迹 | `.context/` |
| 性能数据 | `.performance/` |
| 运行时 dump | `.runtime/` |
| 工具输出 | `.dataagent/tool_outputs/` |
| Worker/子 Agent/Job | `workers/`、`subagents/`、`subagent_output/`、`jobs/` |

轨迹文件：`.context/Run{run_id}_Sub{sub_id}.json` + `.meta.json`，数据节点备份在 `.context/backup/`；
消息文件：`.memory/messages.json`、`.memory/messages_full.json`。

### 8.3 Prompt 与 LLM

- `PromptTemplate` 是从 DataAgent 镜像的 Jinja2 `SandboxedEnvironment` 封装，支持
  `from_string/from_file/from_package_relative/with_partials/apply_prompt_template`；
- `PROMPT_MD_PREFIX = "core/managers/prompt_manager/templates"` 保持不变，模板随包发布；
- 缺少模板、变量或渲染失败会包装为 `ValueError`；
- LLM 注入：`llm_manager.set_default_llm(model)`；`compress_messages(..., llm=model)` 可显式传；
  Flex 风格 runtime 仍通过 `runtime.llm("planner")` 提供。

### 8.4 依赖与 extras

| 安装项 | 内容 |
|---|---|
| 核心 | `networkx>=3.4`、`langchain-core>=1.0,<2`、`jinja2>=3.1`、`loguru>=0.7` |
| `data` | `pandas>=2.2`（表格/结果 IR） |
| `viz` | `pyvis>=0.3` |
| `langgraph` | `langgraph>=1.0,<2`（参考 agent/装饰器示例） |
| `dev` | pytest、pytest-asyncio、ruff |
| `all` | data + viz + langgraph |

---

## 9. 测试与质量保障

### 9.1 当前状态

`pytest -q`：**200 passed, 1 skipped**（Windows / Python 3.12 验证）。

| 测试域 | 数量/说明 |
|---|---|
| `tests/ut/context/` | Context 工厂、JSON 持久化、轨迹导航、IR CRUD、Todo、文件工具、消息历史 32 例、可视化 smoke、record_message/history 回归 |
| 压缩 | `test_layered_context_compression`(5)、`test_compression_infer`(9) |
| 数据 IR | `tests/ut/converter/` 共 74 例 |
| 指代改写 | 42 passed + 1 skipped（skip：Flex YAML/厂商 MODEL 装配，范围外） |
| 画像 | `test_portraiter_disabled` |
| NL2SQL 契约 | 3 例：成功、失败仍落盘、装饰器 |

测试文件名/用例名尽量与 DataAgent 一致；装配改为 `tmp_path` + 显式 `ContextInitOptions`，
少量运行时依赖用鸭子类型/monkeypatch 替代。

### 9.2 尚未完成的验证（如实说明）

- **黄金 JSON 双跑**尚未执行：同一操作序列在 DataAgent 原版与新库各跑一次并规范化比较；
  当前等价性证据主要来自移植后的上游规格测试。
- 开启 LLM 的画像/profiling、`memory_indexer`、`graph_summary`、planner builder 的完整分支缺少独立测试。
- 真实外部 NL2SQL Agent 尚未接线（代码不在本工作区）；最终业务验收需在其仓库按接入指南联调。

---

## 10. 已知边界与演进方向

### 10.1 已知限制

1. **同步文件 IO + 进程内 Factory**：适合单机少量会话；多实例/共享部署需要外部存储。
2. **轮末快照**：崩溃可能丢失当前 run 未 persist 的图改动；不是事件溯源。
3. **LLM 注入以全局默认为主**：`ContextInitOptions` 尚未提供每 Context 独立 llm 字段。
4. **厂商特定能力缺失**：`messages_utils` 的 Anthropic `cache_control` 辅助函数依赖未移植的
   `llm_manager.llm_client/adapters`，调用会失败；不影响消息/压缩主流程。
5. **workspace catalog 不完整**：只移植了路径过滤谓词，Job/Subagent 目录 JSON 管理未移植。
6. **运行时集成被裁掉**：完整 FlexAgent 两轮回测试、Planner 节点、Flex YAML MODEL 装配、
   NL2SQL 六阶段 Agent 本体、REST/ConfigManager 不在 v1 范围。
7. **默认主目录名保留 `.dataagent`**：为行为零漂移；未来可改为 `.agent_context` 并提供迁移。

### 10.2 可能的演进

- **存储后端抽象**：在 `ContextPersistence` 下增加 JSON / SQLite / PostgreSQL 实现；
  可复用 tag `v0.6.0` 的事件序号、幂等、心跳恢复能力。
- **async 门面**：为 LangGraph async 节点提供原生 async API 或 `to_thread` 封装。
- **每 Context 的 LLM/配置注入**：把 `llm`、prompt renderer、path resolver 收进 Options。
- **黄金对照测试**：固定操作脚本与期望 `Run0_Sub0.json`，防止镜像漂移。
- **真实 Agent 适配包**：等外部 NL2SQL 仓库可用后，提供更贴合其 state/节点的预置 hook。

---

## 11. 扩展指南

### 11.1 新增一种 IR 节点类型

1. 在 `core/context/context_ir.py` 增加 `@dataclass class XxxNode(BaseIR)` 及专有字段；
2. 在 `NODE_REGISTRY` 注册 `"Xxx": XxxNode`；
3. 把 `"Xxx"` 加入 `Context.__init__` 的 `node_types` 白名单（`IRManager` 分桶与 `node_counts`）；
4. 如需特殊文件/数据行为，参考 `DataNode` 子类实现 `__post_init__/get_full_data`；
5. 补 `tests/ut/context/test_data_node_crud.py` 风格的 CRUD/恢复用例。

### 11.2 新增一个 LangGraph 阶段录制

```python
from agent_context.integrations.langgraph_nl2sql import record_graph_stage

@record_graph_stage("my_stage")
def my_stage(state):
    ...
```

需要保存业务内容时，在节点内用 `ContextFactory.get_context(...)` 取 Context 后
`register_node(node_type="Action", action="my_stage_detail", params=..., output=...,
success=..., predecessor_node=list(ctx.state.current_pt))`。

### 11.3 替换持久化/路径/LLM

- 路径：优先修改 `utils/runtime_paths.py` 或在 `ContextInitOptions.workspace/config` 注入；
- LLM：`llm_manager.set_default_llm(...)` 或给 `compress_messages` 传 `llm=`；
- 持久化：以 `ContextPersistence.persist_to_json/restore_previous_runs` 为接口边界新增后端，
  保持 node-link JSON 兼容可降低迁移成本。

---

## 12. 术语表

| 术语 | 含义 |
|---|---|
| Context | 一个 user/session/run/sub 的上下文门面与共享状态 |
| IR | Intermediate Representation，节点的强类型数据对象 |
| label | 类型内标识，如 `action00001`；图节点名为 `Type(label)` |
| 指针（pt） | `initial_pt/current_pt` 等图上游离分支位置的节点名集合 |
| run / sub | 会话轮次 / 子 Agent 序号 |
| Fold | 用 LLM 把一段旧消息压缩成摘要消息 |
| IR candidate | 不调 LLM，直接把旧 ToolMessage 替换成 IR 摘要的压缩候选 |
| 薄录制 | 只记录阶段名/状态，不保存 SQL/结果内容的录制方式 |
| 富录制 | 通过 payload/record_message 保存业务输入输出的录制方式 |

---

*本文档随代码演进；若发现实现与文档不一致，以 `src/agent_context/` 当前代码及
[迁移矩阵](context-parity-matrix.md) 的验证状态为准。*
