# Agent Context SDK v0.6.0：技术架构与设计说明

**版本基线：** v0.6.0 基于 v0.5.1 演进，在原有执行上下文持久化能力上完成 F11、F12、F9、F10 四项可靠性加固。本文对应 v0.6.0-fix1 源码基线及其本地验证结果，面向 SDK 维护者、架构师和 Agent 平台开发者。

## 1. 项目定位

Agent Context SDK 是一个 async-first 的 Agent 执行上下文与轨迹持久化组件。它记录 Agent 一次执行期间的步骤、步骤关系、事件、检查点和外部操作状态，并提供查询、事件重放及恢复辅助能力。

SDK 不是 Agent Runtime：不负责 LLM 推理、Prompt、工具选择、业务调度或自动重试。宿主 Agent 决定执行什么；SDK 负责把执行过程可靠地记录下来。

## 2. 设计目标与非目标

**设计目标**
- 低侵入：提供核心 API，并通过 LangGraph / LangChain 适配器接入。
- 可追踪：Session、Run、Node、Edge、Event、Checkpoint 形成可查询轨迹。Artifact 当前仅有预留 ORM 表结构，尚未提供 SDK 管理 API，也不属于可查询轨迹能力。
- 可恢复：heartbeat、stale-run 检测、checkpoint、事件重放和 operation journal 提供恢复线索。
- 并发安全：事件序号、幂等写入和状态转换由数据库事务保障。
- 数据库可选：SQLite 便于本地开发，PostgreSQL 适合多实例服务。
- 生命周期明确：Engine 显式初始化、关闭，支持 async context manager。

**非目标**
- 不替代 LangGraph 自身的 graph checkpointer。
- 不保证外部支付、邮件等副作用 exactly-once。
- 不提供完整多租户授权系统。
- 不替代数据库权限控制和业务审计。
- 不自动迁移 Schema 或自动重启中断的 Agent。

## 3. 总体架构

```text
Host Agent Application
 ├─ LangGraph Workflow ──> ContextGraphRecorder ─┐
 └─ LangChain LLM/Tool ──> ContextCallbackHandler ┤
                                                  ▼
                                      Agent Context SDK
                          Engine / Session / Run / Tracker
                          Navigator / Checkpoint / Reporting
                                                  │
                                                  ▼
                                   SQLAlchemy Async Layer
                                      SQLite / PostgreSQL
                                                  │
                                                  ▼
                                         Alembic Migrations
```

核心层与框架集成层分离。不使用 LangGraph 或 LangChain 时，也可直接使用 Engine、Tracker 和 Navigator。

## 4. 核心领域模型

| 对象 | 含义 | 典型用途 |
|---|---|---|
| Session | 持续的 Agent 会话容器 | 关联同一用户/Agent 的多次执行 |
| Run | 一次具体执行 | 生命周期、输入输出、状态 |
| Node | 执行中的业务步骤 | 问题理解、SQL 生成、工具调用 |
| Edge | Node 之间的关系 | 依赖、流转、执行 lineage |
| Event | Run 内追加式事件 | 状态变化、业务事件、顺序重放 |
| Artifact | 执行产物预留模型 | 当前仅有数据库模型/迁移，尚无公开 SDK API、管理器或轨迹查询集成 |
| Checkpoint | 不可变状态快照 | 恢复边界和执行 frontier |

一个 Session 可以包含多个 Run。Node 表示业务步骤，Edge 表示步骤关系。Event 是 Run 范围内有序追加的数据。Checkpoint 保存状态快照及事件序号边界，供宿主应用自行恢复。

## 5. 模块职责

| 模块 | 职责 |
|---|---|
| `config.py` | 配置对象、环境变量读取、参数校验 |
| `core/engine.py` | Engine 生命周期、数据库入口、Session 管理、stale Run 恢复 |
| `core/session.py` | Session 领域对象、创建和获取 Run |
| `core/run.py` | Run 状态、heartbeat、complete/fail/cancel/interrupt |
| `core/tracker.py` | Node、Edge、Event 写入；NodeHandle；operation journal |
| `core/navigator.py` | 轨迹查询、事件查询、操作记录和事件重放 |
| `core/checkpoint.py` | Checkpoint 保存、读取、列表及恢复上下文 |
| `persistence/database.py` | SQLAlchemy AsyncEngine、连接池和数据库 URL |
| `persistence/models.py` | ORM 数据模型 |
| `migrations/` | Alembic Schema 版本迁移 |
| `integrations/langgraph.py` | LangGraph 节点包装与 lineage 记录 |
| `integrations/langchain.py` | LLM/Tool callback 记录 |
| `integrations/text2sql_graph.py` | 可插拔 Text2SQL 示例流程 |
| `integrations/sql_validation.py` | SQL 只读语句及 schema-aware 校验 |
| `reporting.py` | 将已有轨迹组织成可读报告 |

## 6. 关键执行流程

1. 应用启动，构造 `ContextConfig` 和 `ContextEngine`。
2. 部署阶段先执行 Alembic migration。
3. Engine 初始化并建立数据库连接能力。
4. `get_or_create_session()` 获取或创建 Session。
5. `session.start_run()` 创建 Run。
6. Agent 通过 Tracker 写入 Node、Edge、Event。
7. 成功时 complete；异常时 fail；取消/中断时进入对应终态。
8. Navigator 查询轨迹，Reporting 将轨迹格式化。
9. 应用关闭时 Engine close，释放连接池。

`tracker.node(...)` 是 managed async context manager：进入时创建运行中 Node，正常退出标记完成，异常退出标记失败并继续抛出原异常。

## 7. LangGraph 与 LangChain 的分工

- LangGraph recorder 记录业务工作流节点。
- LangChain callback 记录模型调用和工具调用 span。
- 一个 Graph Node 内可以产生多个 LLM/Tool span。
- 内建 lineage 是顺序型 last-node 关系；复杂 fan-out/fan-in 图需要应用显式维护 predecessor 和 Edge。

## 8. Text2SQL 示例流程

```text
Question → Schema Retrieval → SQL Generation → SQL Validation
                                            ├─ valid → SQL Execution → Answer
                                            └─ invalid → SQL Repair → Validation
```

示例 graph 通过 schema_provider、sql_generator、sql_repairer、sql_executor 等 callable 解耦模型与数据库供应商。它是流程骨架，不是完整 Text2SQL 产品。

## 9. 持久化与迁移

SDK 使用 SQLAlchemy AsyncEngine。SQLite 适合本地开发；PostgreSQL 适合多实例、高并发服务。PostgreSQL driver 通过 `postgres` extra 安装。

迁移链：
- `0001_initial_schema`：初始核心表。
- `0002_run_heartbeat`：Run heartbeat 支持。
- `0003_event_idempotency`：Event 幂等支持。

Engine 初始化不会自动创建或升级 Schema。部署必须先执行 `alembic upgrade head`，数据库和账号由部署/DBA 流程预先创建。

## 10. 并发、幂等与事务一致性

- Event sequence 在数据库事务内分配。
- 幂等键重复且 payload 一致时返回既有事件。
- 幂等键相同但 payload 不同会报冲突，不静默覆盖。
- 相关 Node/Edge/Event 写入由事务边界保证一致性。
- Run 终态转换需要防止并发重复终结。
- PostgreSQL 集成测试覆盖并发事件序号、幂等并发、冲突不消耗序号、终态转换、事务回滚和连接池释放。
- 显式 Run 终态转换会在同一事务中将遗留的 RUNNING 节点收敛为 INTERRUPTED；执行报告可区分 CANCELLED。
- SQLGlot AST 是 SQL 语句类型/只读操作判断的权威来源；复杂 CTE/嵌套 SELECT 当前跳过列级作用域校验，`SELECT INTO` 被拒绝。

## 11. Heartbeat、事件重放与副作用对账

**Heartbeat / stale-run：** 长任务应周期性调用 `run.heartbeat()`。`recover_stale_runs(stale_after=...)` 将超时 RUNNING Run 及活动 Node 标记为 INTERRUPTED，但不会自动重跑 Agent。

**Event replay：** `navigator.replay_events(initial_state, reducer, ...)` 按序将事件折叠为应用状态。序号缺口会抛出 `EventReplayError`。Reducer 应保持纯计算，不应在 replay 时触发外部副作用。

**Operation journal：** `start_operation()`、`complete_operation()`、`fail_operation()` 记录外部操作。中断后可查询 unresolved operations。SDK 不会自动重试或补偿；应用必须用外部系统业务幂等键查询最终状态并 reconcile。


## 12. v0.6.0 可靠性加固

### F11：Stale Run 恢复隔离

`recover_stale_runs()` 先查询符合条件的候选 Run，再逐个使用独立数据库 Session/事务处理。每个 Run 的状态更新、活动 Node 转为 `INTERRUPTED`、对应 Event 写入在同一事务内提交。单个候选处理失败会被记录日志并隔离，不会中断后续候选；失败候选不会进入返回列表，只有成功提交的恢复结果会被返回。候选扫描阶段的数据库错误仍会向调用方传播。

恢复时通过带 stale 条件的条件更新 claim Run，避免与并发 heartbeat 或其他恢复 worker 竞争时重复恢复。`limit` 限制本轮预先选取的候选数量，而不是成功恢复数量。

### F12：恢复时间统一为 UTC

传入的 `now` 统一规范化为带时区 UTC datetime：naive datetime 按 UTC 解释以保持兼容；aware datetime 转换到 UTC。未传 `now` 时使用当前 UTC 时间。`stale_after` 接受秒数或 `timedelta`，必须为有限且大于零的值；`limit` 若提供必须是大于等于 1 的整数。参数校验发生在候选查询和数据库恢复操作之前。

### F9：公共边界输入校验

公共 SDK 写入入口统一执行字符串、长度、空白、Mapping 和枚举校验，并检查 predecessor 集合中的重复 ID。主要长度边界包括：`user_id` 255、`agent_id`/`node_type`/`event_type`/`operation_type` 100、Session/Run/Node/Edge/predecessor ID 36、`name` 255、幂等键及 operation key 255、error 4000 字符。Mapping 参数拒绝非 Mapping 输入；明确允许 `None` 的 Mapping 参数按空映射处理。`NodeStatus` 与 `EdgeType` 要求传入对应枚举实例。

### F10：重复关系 SDK 异常

- `DuplicateEdgeError(ValueError)`：同一 Run 中，`source_node_id`、`target_node_id`、`edge_type` 三元组已存在时抛出；并发插入触发唯一约束冲突后，SDK 会再次查询确认重复关系，确认后才转换为该异常。
- `DuplicatePredecessorError(ValueError)`：`add_node(predecessors=...)` 收到重复 predecessor ID 时抛出。
- 两个异常均从 `agent_context` 顶层包导出。未确认是重复 Edge 的其他 `IntegrityError` 不会被转换，会继续向上传播。

v0.6.0 不修改 ORM Schema 和 Alembic migration，无需新增 Migration。

## 13. v0.6.0 配置与生命周期

| 环境变量 | 默认值 | 说明 |
|---|---:|---|
| `AGENT_CONTEXT_DATABASE_URL` | `sqlite+aiosqlite:///./agent_context.db` | 异步数据库 URL |
| `AGENT_CONTEXT_ECHO` | `false` | SQL 日志 |
| `AGENT_CONTEXT_POOL_SIZE` | `5` | 连接池基础连接数 |
| `AGENT_CONTEXT_MAX_OVERFLOW` | `10` | 溢出连接数，-1 不限制 |
| `AGENT_CONTEXT_POOL_TIMEOUT` | `30` | 获取连接等待秒数 |
| `AGENT_CONTEXT_POOL_RECYCLE` | `1800` | 连接回收秒数，-1 禁用 |
| `AGENT_CONTEXT_POOL_PRE_PING` | `true` | 使用前探测连接 |

v0.5.0 起提供不可变 `ContextConfig`、环境变量加载与显式 overrides；Engine 的 `initialize()` / `close()` 幂等，支持 async context manager、关闭后重新初始化，并可查询生命周期状态。建议每个应用进程复用一个 Engine。

## 14. 安全与隐私边界

- LangChain callback 默认 `capture_content=False`，避免默认持久化 Prompt 和 Tool 内容。
- 开启内容捕获前评估密钥、个人信息和业务敏感数据风险。
- SQL validator 不是安全边界；生产必须使用只读 DB 账号、数据库权限和 statement timeout。
- 凭证应由 Secret/环境变量注入，不要提交到仓库。
- user_id 校验不等于完整多租户授权；业务层仍须验证访问权限。
- 为轨迹数据定义字段白名单、脱敏规则、保留期限和删除策略。

## 15. 测试与生产上线检查

测试模块覆盖核心 SDK、配置、Engine 生命周期、Reporting，以及 opt-in PostgreSQL 集成测试。v0.6.0-fix1 在用户本地 Python 3.12 环境的验证结果：完整测试套件 `76 passed`、`3 warnings`；单独执行 PostgreSQL 集成模块为 `9 passed`。完整套件的 76 项已包含这 9 项 PostgreSQL 测试，不能将两次执行的数量相加。三个 warning 是 Python 3.12 对 `sqlite3` 默认 datetime adapter 的 DeprecationWarning，不是测试失败。

生产检查：
1. 在目标 PostgreSQL 版本执行完整 migration 和集成测试；本次 v0.6.0 验证使用专用测试数据库，生产上线仍需在目标环境单独验证。
2. 按实例数估算连接池：实例数 ×（pool_size + max_overflow）。
3. 配置数据库备份、恢复演练、连接数和磁盘告警。
4. 为长任务接入 heartbeat。
5. 为外部副作用设计业务幂等键与 reconcile。
6. 明确数据脱敏、保留期限和访问控制。
7. 为并行图显式维护边关系并执行压力测试。

## 16. 核心 API 速查

- Engine：`initialize()`、`close()`、`get_or_create_session()`、`recover_stale_runs()`
- Session：`start_run()`、`get_run()`
- Run：`heartbeat()`、`complete()`、`fail()`、`cancel()`、`interrupt()`
- Tracker：`add_node()`、`node()`、`update_node()`、`patch_node_payload()`、`record_event()`、`add_edge()`、`start_operation()`、`complete_operation()`、`fail_operation()`
- Navigator：`get_node()`、`list_nodes()`、`list_events()`、`list_operations()`、`list_unresolved_operations()`、`replay_events()`、`get_trajectory()`
- Checkpoint：`save()`、`get()`、`latest()`、`list()`、`resume_context()`
