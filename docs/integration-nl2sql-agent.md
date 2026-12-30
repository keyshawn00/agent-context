# 接入指南：在我们自己的 LangGraph NL2SQL/Text2SQL Agent 中使用 agent-context

本指南面向拿到 NL2SQL agent 仓库的工程师。agent-context v1 是 **DataAgent context 子系统的同名镜像抽取版**：
模块路径、类名、方法名、JSON 文件格式与 DataAgent 保持一致，仅根包前缀为 `agent_context`。

- 运行形态假设：Python 3.11+、LangGraph/LangChain、单机/少量会话（本地工作区 JSON 持久化）。
- 不依赖 DataAgent 的 Agent 运行时、ConfigManager、LLM 厂商接入；LLM 能力通过注入的模型对象使用。
- 可运行参考实现：[`examples/nl2sql_langgraph_agent/agent.py`](../examples/nl2sql_langgraph_agent/agent.py)（无需 LLM Key）。

---

## 1. 安装

```bash
# 在 agent-context 仓库（发布后可改为 pip install agent-context）
python -m venv .venv
./.venv/Scripts/pip install -e ".[langgraph,data]"   # Windows Git Bash
# source .venv/bin/activate && pip install -e ".[langgraph,data]"   # Linux/macOS
```

核心依赖：`networkx`、`langchain-core`、`jinja2`、`loguru`；`langgraph`/`pandas`/`pyvis` 为 extras。
`pandas` 采用惰性导入，仅读取表格或使用数据 IR 功能时需要 `data` extra。

## 2. 五分钟跑通参考 Agent

从仓库根目录执行（使用已安装依赖的 Python 或虚拟环境解释器）：

```bash
PYTHONUTF8=1 python examples/nl2sql_langgraph_agent/agent.py
# Windows Git Bash + 本仓库 .venv：
# PYTHONUTF8=1 ./.venv/Scripts/python examples/nl2sql_langgraph_agent/agent.py
```

产物：

```
nl2sql_demo_workspace/
  sales.db
  .context/Run0_Sub0.json     # networkx node-link 轨迹，可用 networkx.node_link_graph(..., edges="edges") 加载
```

参考 agent 演示了完整修复环：`perceptor → generator(错误列 product) → validator(失败) → reflector(改 product_name)
→ validator(通过) → executor`，每个阶段是一个 `triggers` 边连接的 `Action` 节点，另有一个富 `sql_trace`
节点（最终 SQL/修复次数/结果行）和终点 `Response`（最终 SQL）。

## 3. 核心概念与 DataAgent 命名对照

| 概念 | API | 说明 |
|---|---|---|
| 四元组实例 | `ContextFactory.get_context(user_id, session_id, run_id, sub_id=0, options=ContextInitOptions(workspace=...))` | 同一 user/session/run/sub 复用同一 `Context`（进程内单例 + 锁） |
| 起点 | `context.register_query(query, additional_files=[])` | 每轮一个 `Query(query00000)` |
| 阶段/动作 | `context.register_node(node_type="Action", action=..., params=..., output=..., success=..., predecessor_node=[...], edge_type="triggers")` | 业务数据放 `params/output`（dict） |
| 修改节点 | `context.modify_node(graph_node_label="Action(action00001)", changes={"output": ..., "success": True})` | 工具返回后回填；旧值进入 IR `history` |
| 终点 | `context.register_node(node_type="Response", response=sql, reasoning_content="", predecessor_node=[...])` | 通常由 `recorder.finish` 自动写 |
| 落盘 | `context.persist_to_json()` / `persist_meta_to_json()` | 写 `<workspace>/.context/Run{run_id}_Sub{sub_id}.json` |
| 跨轮恢复 | `context.restore_previous_runs(user_id=..., session_id=..., current_run_id=run_id, sub_id=0)` | 新 run 启动时重建历史图并以 `continues_to` 桥接 |
| NL2SQL 录制器 | `agent_context.agents.nl2sql.context_recorder.NL2SQLContextRecorder` | 与 DataAgent 同名同类，ContextVar 绑定，post-hook 风格 |
| LangGraph 装饰器 | `agent_context.integrations.langgraph_nl2sql.record_graph_stage(node_name)` | 原生 LangGraph 节点的阶段录制装饰器 |

节点类型只能是 `Query/Response/State/Action/Knowledge/Tool/Table/Column/File/Script`
（`NODE_REGISTRY` 封闭集合）；NL2SQL 的各阶段统一记为 `Action`，用 `action` 字段区分
（`perceptor/generator/validator/reflector/executor`），自定义富轨迹也用 `Action(action="sql_trace")`。

## 4. 接入到你们的 LangGraph NL2SQL Agent（推荐写法）

### 4.1 每轮生命周期（在图外的 service/runner 层）

```python
from agent_context.core.context.context import ContextFactory, ContextInitOptions
from agent_context.agents.nl2sql.context_recorder import NL2SQLContextRecorder

options = ContextInitOptions(workspace=workspace_dir, config={})
recorder = NL2SQLContextRecorder.create(
    state={
        "workspace": str(workspace_dir),
        "user_id": user_id,
        "session_id": session_id,
        "run_id": run_id,          # 会话内整数轮次；首轮 0
        "sub_id": 0,
    },
    question=question,
    session_id=session_id,
    config={},
)
if recorder is None:              # 初始化失败会返回 None，不能继续 bind
    raise RuntimeError("Failed to initialize NL2SQL context recorder")

token = recorder.bind()           # 放入 ContextVar，装饰器/节点内即可取用
final_state = None
completed = False
try:
    final_state = graph.invoke(initial_state, config=config)   # 或 await graph.ainvoke(...)
    completed = True
finally:
    try:
        # 正常完成时写 Response(state["sql"])；异常/取消时 completed=False，
        # 仅持久化已经记录的阶段 Action，不写 Response。
        recorder.finish(final_state=final_state, completed=completed)
    finally:
        NL2SQLContextRecorder.reset(token)
```

异常/取消路径也会经过 `finally`，因此已记录的阶段 Action 仍会 `persist_to_json()`。
`finish()` 自身对录制/落盘异常只记日志，不会覆盖图调用的原始异常。

### 4.2 录制每个 LangGraph 阶段（二选一）

**方式 A：装饰器（推荐，最贴近参考实现）**

```python
from agent_context.integrations.langgraph_nl2sql import record_graph_stage

@record_graph_stage("generator")
def generator(state):
    sql = scripted_or_llm_generate(state)
    return {"sql": sql}
```

装饰器在节点成功后通过 ContextVar 找到 recorder，自动 `record_action(node_name, state)`，
语义与 DataAgent 的 `record_action_hook` 一致（`action=<node_name>`、`edge_type="triggers"`）。
异步节点（`async def`）同样支持；若在 async 图中直接调用同步 Context 的文件 IO 有顾虑，可用
`await asyncio.to_thread(recorder.record_action, node_name=name, state=state)`。

**方式 B：在节点内部显式记录（需要把 SQL/错误一起存时）**

```python
recorder = _CURRENT_RECORDER.get()      # from agent_context.agents.nl2sql.context_recorder
if recorder is not None:
    recorder.record_action(node_name="validator", state=state)
```

> 注意：薄录制只存"阶段名 + 成功状态"，**不存 SQL 文本/校验错误/结果行**。这些业务内容需要
> 按 4.3 显式写入。

### 4.3 保存 SQL、校验错误、修复过程与结果（富 payload 约定）

在关键节点或图结束后，向 Context 写带 `params/output` 的 Action 节点：

```python
ctx = ContextFactory.get_context(user_id, session_id, run_id, 0)

# 例如 validator 失败时
ctx.register_node(
    node_type="Action",
    description="sql validation failure",
    predecessor_node=list(ctx.state.current_pt),
    edge_type="triggers",
    action="sql_validation",
    params={"candidate_sql": sql, "stage": "validator", "repair_attempts": attempts},
    output={"valid": False, "error": validation_error},
    success=False,
)

# 执行成功后（大结果集建议写文件/Artifact，节点只存引用与行数）
ctx.register_node(
    node_type="Action",
    description="sql execution trace",
    predecessor_node=list(ctx.state.current_pt),
    edge_type="produces",
    action="sql_execution",
    params={"final_sql": final_sql},
    output={"row_count": len(rows), "rows_ref": "artifacts/run0_result.json"},
    success=True,
)
```

如果你们的 NL2SQL agent 是 **ReAct/工具调用型**（LLM 产生 `tool_calls`，ToolMessage 返回结果），
直接镜像使用 DataAgent 的消息→轨迹映射：

```python
from agent_context.utils.messages_utils import record_message
record_message(ctx, ai_message)     # AIMessage -> State 节点 + 每个 tool_call 一个 Action(output="Pending")
record_message(ctx, tool_message)   # ToolMessage -> 按 Action(tool_call_id) 回填 output/success
```

## 5. 多轮对话与历史恢复

- 同一 `session_id` 多轮：`run_id` 递增（0、1、2…），每轮独立 `Context` 与 `Run{run_id}_Sub0.json`。
- 推荐在本轮 Query 注册之前显式恢复一次（幂等，内部 `state.restored` 防重）：

```python
ctx = ContextFactory.get_context(
    user_id=user_id,
    session_id=session_id,
    run_id=run_id,
    sub_id=0,
    options=options,          # 必须与首轮使用同一个 workspace/config
)
if run_id > 0:
    ctx.restore_previous_runs(user_id=user_id, session_id=session_id,
                              current_run_id=run_id, sub_id=0)
```

也可以不显式调用：`run_id > 0` 时，首次 `ctx.register_query()`（包括 `NL2SQLContextRecorder.create()`
内部的调用）会先自动恢复历史，再分配新的 Query 编号。这样可避免当前轮与历史轮都生成
`Query(query00000)` 而发生标签冲突。

恢复会读取历史 `Run*_Sub*.json` 重建 IR/图；随后注册本轮 Query 时，会把上一轮 Response/叶子以
`continues_to` 边桥接到本轮 Query。若在注册 Query 之后才显式调用 restore，由于自动恢复已经发生，
重复调用会直接返回。
消息级历史（喂给 LLM 的 LangChain 消息）使用 `agent_context.core.context.message_history` 的
`read_messages_file/write_messages_file/serialize_message/sanitize_messages`（含孤儿 tool_call 清洗与
token/耗时统计），文件约定为 `<workspace>/.memory/messages.json`。

## 6. 上下文窗口压缩（可选，接 LLM 前）

```python
from agent_context.utils.compression_utils import compress_messages, compress_strategy

strategy = compress_strategy(token_limit=32768, message_cnt=200)
compressed = compress_messages(messages, strategy, llm=your_chat_model)  # llm 需实现 invoke
```

压缩策略与 DataAgent 一致：保头（System+首 User）保尾、保护完整 AI/Tool 组、超双水位先尝试
IR 摘要候选、否则用 `fold_messages.md` 调 LLM 折叠到 0.6 低水位并重试。LangGraph pre-hook 形态见
`agent_context.core.flex.hooks.pruner.pruner`（runtime 用鸭子类型：`runtime.env.compress_token_limit`
等、`runtime.llm("planner")`）。

## 7. 单机/并发与运维注意

- `ContextFactory` 是**进程内**字典 + 线程锁：单进程多线程/一个事件循环内使用安全；多进程/多 worker
  部署时让每个进程使用独立 `workspace` 目录，或后续启用 v0.6 tag（`v0.6.0`）中的 DB/事件存储后端。
- 所有路径可用 `ContextInitOptions(workspace=...)` 显式指定；不配置时走 `agent_context.utils.runtime_paths`
  的 DataAgent 同名布局（默认主目录字符串暂为 `~/.dataagent`，可通过参数/环境覆盖）。
- 中文 Windows 控制台建议 `PYTHONUTF8=1 PYTHONIOENCODING=utf-8`，JSON 均以 UTF-8、`ensure_ascii=False` 写入。
- 轨迹 JSON 用 `networkx.node_link_graph(payload, edges="edges")` 读取（持久化时显式使用 `edges` 键）。

## 8. 验收清单（接入你们 agent 仓库时）

1. 干净 venv 安装 `agent-context[langgraph,data]` 成功；
2. 参考 agent 运行后生成 `Run0_Sub0.json`，其中包含 Query、按阶段顺序的 Action（含一次 validator 重复
   与 reflector 修复）、`sql_trace`、Response；
3. 你们 agent 的一个真实多轮/修复会话按第 4 节接入后，JSON 轨迹可用 networkx 加载且阶段顺序正确；
4. 第二轮 `restore_previous_runs` 能看到上一轮节点与 `continues_to` 边；
5. （可选）`record_message` 正确生成/回填工具 Action；压缩在伪造超长历史下把消息降到低水位。

契约自动化测试见 `tests/integrations/test_nl2sql_recorder_contract.py`。
