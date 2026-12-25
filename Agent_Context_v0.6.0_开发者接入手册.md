# Agent Context SDK v0.6.0：开发者接入手册

**目标读者：** 将 SDK 集成到现有 Python Agent 的开发者。

## 1. 接入边界

宿主 Agent 仍负责模型调用、Prompt、工具选择、业务逻辑、SQL 执行、授权和重试策略。SDK 负责持久化 Session/Run/Node/Edge/Event、查询轨迹、checkpoint、事件重放和副作用对账线索。

## 2. 环境要求

- Python 3.11+
- 本地开发：SQLite + aiosqlite
- 生产部署：PostgreSQL + asyncpg
- 可选集成：LangGraph、LangChain、SQLGlot
- Schema 管理：Alembic

## 3. 安装

### 3.1 源码开发

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -e ".[dev,integrations]"
```

若 PowerShell 禁止执行激活脚本：

```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
.\.venv\Scripts\Activate.ps1
```

### 3.2 Wheel 安装

```powershell
# 在项目源码根目录执行，先构建 wheel
python -m pip install --upgrade build
python -m build --wheel
python -m pip install .\dist\agent_context-0.6.0-py3-none-any.whl
```

如果只是本地开发或验证，优先使用 §3.1 的 editable 安装方式。源码 ZIP 默认不附带预构建 wheel；`dist/` 是执行构建命令后生成的目录。

按需安装 extras：

```powershell
python -m pip install "agent-context[postgres,migrations]"
python -m pip install "agent-context[integrations]"
```

Wheel 是 SDK 的安装分发包，不是运行程序。第三方依赖仍需按包元数据安装；离线环境应使用内部 PyPI 或 wheelhouse。

### 3.3 验证

```powershell
python -c "import agent_context; print(agent_context.__version__)"
```

预期版本为 `0.6.0`。

## 4. 数据库和 Migration

SQLite 默认 URL：

```text
sqlite+aiosqlite:///./agent_context.db
```

源码仓库根目录运行：

```powershell
alembic upgrade head
```

PostgreSQL 安装驱动并配置 URL：

```powershell
python -m pip install "agent-context[postgres,migrations]"
$env:AGENT_CONTEXT_DATABASE_URL = "postgresql+asyncpg://USER:PASSWORD@HOST:5432/agent_context"
alembic upgrade head
```

Wheel 安装后可定位包内 Alembic 配置：

```powershell
$alembicConfig = python -c "from pathlib import Path; import agent_context; print(Path(agent_context.__file__).with_name('alembic.ini'))"
alembic -c $alembicConfig upgrade head
```

**重要：** `ContextEngine.initialize()` 不会自动建表或升级表。部署流水线必须先执行 migration，再启动 Agent。密码不要硬编码或提交仓库。

## 5. 配置

| 环境变量 | 默认值 | 说明 |
|---|---:|---|
| `AGENT_CONTEXT_DATABASE_URL` | `sqlite+aiosqlite:///./agent_context.db` | 数据库 URL |
| `AGENT_CONTEXT_ECHO` | `false` | SQL 日志 |
| `AGENT_CONTEXT_POOL_SIZE` | `5` | 基础连接池大小 |
| `AGENT_CONTEXT_MAX_OVERFLOW` | `10` | 溢出连接数，-1 不限制 |
| `AGENT_CONTEXT_POOL_TIMEOUT` | `30` | 获取连接等待秒数 |
| `AGENT_CONTEXT_POOL_RECYCLE` | `1800` | 连接回收秒数，-1 禁用 |
| `AGENT_CONTEXT_POOL_PRE_PING` | `true` | 使用前检查连接 |

```python
from agent_context import ContextConfig, ContextEngine

config = ContextConfig.from_env(
    pool_size=10,
    max_overflow=20,
    pool_timeout=30,
)
engine = ContextEngine(config=config)
```

也支持传统构造方式：

```python
engine = ContextEngine(
    "postgresql+asyncpg://USER:PASSWORD@HOST:5432/agent_context",
    pool_size=10,
    max_overflow=20,
)
```

`ContextConfig` 不可变，可用 `with_overrides()` 创建新配置。不要同时传入 config 和冲突的数据库配置参数。

## 6. 最小接入示例

```python
import asyncio
from agent_context import ContextEngine

async def main():
    async with ContextEngine() as engine:
        session = await engine.get_or_create_session(
            user_id="user-001",
            session_id="conversation-001",
            agent_id="my-agent",
            metadata={"environment": "dev"},
        )
        run = await session.start_run(
            input_text="Summarize the latest sales",
            metadata={"request_id": "req-001"},
        )

        async with run.tracker.node(
            "Question",
            name="capture_question",
            input={"text": "Summarize the latest sales"},
        ) as node:
            await node.set_output({"accepted": True})

        async with run.tracker.node(
            "Answer",
            name="compose_answer",
            input={"question": "Summarize the latest sales"},
        ) as node:
            await node.set_output({"answer": "Sales increased..."})

        await run.complete(output={"status": "ok"})
        trajectory = await run.navigator.get_trajectory()
        print(trajectory)

asyncio.run(main())
```

建议每个应用进程复用一个 Engine，并将初始化和关闭挂到应用 lifespan。

## 7. LangGraph 接入

```python
from typing import TypedDict
from langgraph.graph import START, END, StateGraph
from agent_context import ContextEngine
from agent_context.integrations.langgraph import ContextGraphRecorder

class State(TypedDict, total=False):
    question: str
    answer: str
    context_last_node_id: str | None

async def answer_question(state: State):
    return {"answer": f"Processed: {state['question']}"}

async def main():
    async with ContextEngine() as engine:
        session = await engine.get_or_create_session(user_id="u-1", agent_id="my-agent")
        run = await session.start_run(input_text="Hello")
        recorder = ContextGraphRecorder(run)

        @recorder.wrap_node("answer_question", node_type="Answer")
        async def tracked_answer_question(state: State):
            return await answer_question(state)

        graph = StateGraph(State)
        graph.add_node("answer_question", tracked_answer_question)
        graph.add_edge(START, "answer_question")
        graph.add_edge("answer_question", END)
        app = graph.compile()

        try:
            result = await app.ainvoke({
                "question": "Hello",
                "context_last_node_id": None,
            })
            await run.complete(output=result)
        except Exception as exc:
            await run.fail(error=f"{type(exc).__name__}: {exc}")
            raise
```

内建 lineage 是顺序型 `context_last_node_id`。复杂 fan-out/fan-in 图应显式维护 predecessor 和 Edge。

## 8. LangChain callback 接入

```python
from agent_context.integrations.langchain import ContextCallbackHandler

handler = ContextCallbackHandler(run)  # 默认 capture_content=False
result = await chain.ainvoke(
    {"question": "Show top products"},
    config={"callbacks": [handler]},
)
```

默认不捕获 Prompt 和 Tool 内容。只有经过隐私评估后才考虑开启内容捕获；不要记录 API Key、个人信息或敏感业务数据。

## 9. 可选 Text2SQL graph

```python
from agent_context.integrations.text2sql_graph import build_text2sql_graph, run_text2sql

graph = build_text2sql_graph(
    schema_provider=schema_provider,
    sql_generator=sql_generator,
    sql_repairer=sql_repairer,
    sql_executor=sql_executor,
    context_run=run,
    max_repairs=2,
)
result = await run_text2sql(
    graph, "Show the top 10 customers", context_run=run
)
```

callable 由宿主应用实现，可同步或异步。模型供应商、数据库连接和 SQL 执行由宿主应用控制。它是流程骨架，不是完整 Text2SQL 产品。

## 10. SQL Validation

`validate_read_query()` 提供基础只读校验：限制单条 SELECT/WITH、拒绝常见写操作；安装 SQLGlot 时进行结构解析；提供 schema 时校验支持范围内的表/列。

它不是数据库安全边界。对于 CTE/嵌套 SELECT，当前版本会执行语句结构与只读操作检查，但暂不执行完整的跨作用域列名校验；因此这类查询不能依赖 SDK 的 schema 校验发现所有未知列。生产必须使用只读 DB 账号、statement timeout、资源限制和审计。

## 11. 查询轨迹与报告

```python
trajectory = await run.navigator.get_trajectory()
nodes = await run.navigator.list_nodes(
    status="COMPLETED", node_type="SQLExecution", limit=50
)
events = await run.navigator.list_events(
    event_type="BUSINESS_VALIDATION_PASSED",
    after_sequence=0,
    limit=100,
)

from agent_context import build_execution_report, format_execution_report
report = build_execution_report(trajectory, result={"answer": "Done"})
print(format_execution_report(report))
```

Navigator 负责数据库读取；Reporting helper 只格式化已有轨迹。

## 12. 幂等事件与重放

```python
await run.tracker.record_event(
    "ORDER_SUBMITTED",
    payload={"order_id": "order-123"},
    idempotency_key="order-123-submitted",
)
```

相同 Run、相同 key、相同 event type、相同 node_id 和相同 payload 会返回原事件；同 key 对应的事件类型、节点或 payload 不同会产生冲突。幂等指纹包含 `event_type`、`node_id` 和 `payload`。

**写入生命周期：** Event、Node、Edge、Operation、Checkpoint 和 heartbeat 等写操作必须在 Run 进入 `COMPLETED`、`FAILED`、`CANCELLED` 或 `INTERRUPTED` 终态之前完成。终态后不能继续追加写入；当前版本即使使用相同幂等键重试，也不会绕过终态写入限制。建议将 `complete()` / `fail()` 放在所有记录与 checkpoint 操作之后。

```python
replay = await run.navigator.replay_events(
    initial_state={"count": 0},
    reducer=lambda state, event: {"count": state["count"] + 1},
    after_sequence=0,
)
restored_state = replay["state"]
print(restored_state)
print("Applied events:", replay["applied_event_count"])
```

Reducer 只做纯状态计算。事件序号不连续会抛出 `EventReplayError`。

## 13. Checkpoint 与恢复

```python
checkpoint = await run.checkpoint.save(
    state_snapshot={"step": "validated", "sql": "SELECT ..."},
    graph_snapshot={"version": 1},
    frontier=["execute_sql"],
)
resume_info = await run.checkpoint.resume_context(checkpoint["id"])
```

Checkpoint 提供恢复边界和后续事件上下文，不会自动恢复 LangGraph，也不会自动重做外部操作。

## 14. Heartbeat 与 stale Run

长任务定期调用：

```python
await run.heartbeat()
```

运维任务可按阈值执行：

```python
from datetime import timedelta

recovered = await engine.recover_stale_runs(
    stale_after=timedelta(minutes=5),
    limit=100,
)
```

`stale_after` 必须是有限且大于零的秒数或 `timedelta`；`limit` 若提供，必须是大于等于 1 的整数。`now` 若提供，必须是 `datetime`：naive datetime 按 UTC 解释，带时区的 datetime 会转换为 UTC。恢复候选按最后活动时间排序；`limit` 限制本轮选取的候选 Run 数量。

每个候选 Run 在独立事务中恢复。某个 Run 恢复失败会记录日志并跳过，不会阻止后续候选继续处理；只有成功提交恢复事务的 Run 才会出现在返回列表中。Run 及其活动 Node 会标记为 `INTERRUPTED`，不会自动重跑。阈值需结合 heartbeat 周期、任务时长和网络抖动设置。

## 15. v0.6.0 输入校验与重复关系异常

v0.6.0 在公共 SDK 写入边界增加了统一参数校验。校验失败会在执行数据库写入前抛出 `TypeError` 或 `ValueError`，请在调用方传入合法参数，不要依赖数据库约束代替参数校验。

主要规则如下：

| 参数类别 | 校验规则 |
|---|---|
| `user_id` | 非空白字符串，最长 255 字符 |
| `agent_id`、`node_type`、`event_type`、`operation_type` | 非空白字符串，最长 100 字符 |
| `session_id`、`run_id`、`node_id`、Edge 两端 ID、predecessor ID | 非空白字符串，最长 36 字符 |
| `name` | `None` 或非空白字符串，最长 255 字符 |
| `idempotency_key`、`operation_key` | 非空白字符串，最长 255 字符 |
| `error` | 非空白字符串，最长 4000 字符 |
| `payload`、`metadata`、`patch`、`result` 等映射参数 | 必须为 Mapping/dict；允许 `None` 的参数会按空映射处理 |
| `NodeStatus`、`EdgeType` | 必须传入对应枚举类型，不能传任意字符串 |
| `predecessors` | 必须为 list/tuple；同一列表中不能重复声明 predecessor ID |

字符串校验会拒绝空字符串和纯空白字符串，也会拒绝超过字段长度上限的值。长度限制按 Python 字符串长度计算。

重复关系使用两个不同的 SDK 异常表示，均可从顶层包导入：

```python
from agent_context import DuplicateEdgeError, DuplicatePredecessorError

# 同一个 Run 中，完全相同的 source / target / edge_type 已存在
try:
    await run.tracker.add_edge(
        source_node_id="node-a",
        target_node_id="node-b",
    )
except DuplicateEdgeError:
    # 按业务需要忽略、记录或返回冲突
    pass

# add_node(predecessors=...) 中重复出现同一个 predecessor ID
try:
    await run.tracker.add_node(
        node_type="Aggregation",
        predecessors=["node-a", "node-a"],
    )
except DuplicatePredecessorError:
    # 修正输入中的重复 predecessor
    raise
```

`DuplicateEdgeError` 和 `DuplicatePredecessorError` 都继承自 `ValueError`。并发请求同时创建相同 Edge 时，SDK 会在数据库唯一约束冲突后确认重复 Edge，并将该场景转换为 `DuplicateEdgeError`；如果完整 Edge 并不存在，则原始数据库完整性异常会继续抛出，不会把所有 `IntegrityError` 都误判为重复 Edge。

## 16. 外部副作用对账

```python
await run.tracker.start_operation(
    "payment-123", "CHARGE_PAYMENT",
    payload={"order_id": "order-123"},
)
# 宿主应用调用支付服务，并使用支付服务支持的业务幂等键
await run.tracker.complete_operation(
    "payment-123",
    result={"provider_transaction_id": "txn-456"},
)
```

若外部操作成功后进程崩溃、完成记录尚未写入，恢复后需查询外部系统状态并 reconcile。SDK 不会自动重试或补偿。

## 17. 部署和运维

- 每个应用进程一个 Engine。
- Migration 作为独立发布步骤执行，避免多实例启动竞争。
- 连接池总量估算：实例数 ×（pool_size + max_overflow），另预留运维连接。
- 生产使用 PostgreSQL，配置备份、恢复演练、连接数和磁盘告警。
- 长任务接入 heartbeat；外部副作用实现业务幂等和对账。
- 明确轨迹字段白名单、脱敏规则、保留期限和访问控制。

## 18. 常见问题

**initialize 会自动建表吗？** 不会，先执行 Alembic migration。

**每个请求都创建 Engine 可以吗？** 不建议，进程级复用 Engine。

**SQLite 适合多实例共享写吗？** 不推荐，多实例服务建议 PostgreSQL。

**SDK Checkpoint 等于 LangGraph Checkpointer 吗？** 不等于，两者用途不同。

**Run 标记 INTERRUPTED 后会自动续跑吗？** 不会，应用需实现恢复策略。

**幂等事件能保证支付只执行一次吗？** 不能，外部系统也必须支持业务幂等和状态查询。

**SQL validator 能替代只读账号吗？** 不能，数据库权限是最终安全边界。
