# agent-context

面向 Agent 的**上下文工程与轨迹管理库**：强类型 IR 节点、networkx 轨迹 DAG、跨轮 JSON 恢复、
LangChain 消息历史、分层压缩/LLM 摘要、Todo/Plan、用户记忆、跨轮指代改写、数据 IR 转换与可视化。

本项目是 [DataAgent](../dataagent)（`datagallery-dataagent`，Apache-2.0）**context 子系统的同名镜像抽取版**：
内部目录、文件名、类/函数/常量、节点与边类型、JSON 文件格式、测试名均与 DataAgent 保持一致，
仅根包前缀由 `dataagent` 改为 `agent_context`。**不包含** DataAgent 的 NL2SQL Agent 运行时、
Flex planner/executor、REST 服务、ConfigManager 或 LLM 厂商接入。

> **版本说明**：v1.0 是定位重写。旧 v0.6 的 async SQLAlchemy 事件存储 SDK
> （Session/Run/Event/Checkpoint、原子序号、心跳恢复）已冻结在 git tag `v0.6.0`，
> 不在 v1 主线；未来可作为多用户/多实例场景的可选存储后端。

## 特性

- **IR 与轨迹**：`Query/Response/State/Action/Knowledge/Tool/Table/Column/File/Script` 10 类节点，
  `NODE_REGISTRY` + `IRManager`，字段修改历史；DAG 编辑、边类型推断、活跃分支、剪枝、血缘、失败复盘。
- **持久化与跨轮恢复**：`<workspace>/.context/Run{run_id}_Sub{sub_id}.json`（networkx node-link）
  + `.meta.json`；`restore_previous_runs` 重建历史并以 `continues_to` 桥接。
- **消息上下文**：LangChain 消息序列化/反序列化、孤儿 tool-call 清洗、分轮 token/耗时/缓存统计、
  `.memory/messages.json` 与 `messages_full.json` 审计流水。
- **分层压缩**：token/消息双水位、保头保尾窗口、完整 AI/Tool 组保护、IR 摘要候选、
  Jinja2 `fold_messages.md` LLM 折叠、0.6 低水位重试（`compression_utils` + `pruner`）。
- **NL2SQL 接入**：同名 `NL2SQLContextRecorder`（ContextVar + 阶段 Action）、
  LangGraph `@record_graph_stage` 装饰器、可运行参考 agent 与[接入指南](docs/integration-nl2sql-agent.md)。
- **其他**：Todo/Plan、用户/会话画像与 `MEMORY.md`、跨轮指代改写、数据 IR 转换、pyvis HTML 轨迹、
  ContextVar 运行时作用域、工具注入上下文。

## 安装

Python >= 3.11。

```bash
pip install -e ".[langgraph,data]"     # 开发仓库内
# 可选 extras：data=pandas（数据 IR）、viz=pyvis（HTML 轨迹）、langgraph=LangGraph 示例
```

核心依赖：`networkx`、`langchain-core`、`jinja2`、`loguru`。LLM 能力不绑定厂商：
通过 `llm_manager.set_default_llm(your_model)` 注入实现 `invoke`/`ainvoke` 的模型，
或向压缩/画像/指代组件显式传入；不调用 LLM 的能力无需配置。

## 快速开始

```python
from agent_context.core.context.context import ContextFactory, ContextInitOptions

options = ContextInitOptions(workspace="./workspace", config={})
ctx = ContextFactory.get_context(
    user_id="u1", session_id="s1", run_id=0, sub_id=0, options=options,
)
ctx.register_query(query="查询销售额最高的商品")
ctx.register_node(
    node_type="Action", description="generate sql",
    predecessor_node=list(ctx.state.current_pt), edge_type="triggers",
    action="generator", params={"question": "..."}, output="SELECT ...", success=True,
)
ctx.register_node(
    node_type="Response", description="final",
    predecessor_node=list(ctx.state.current_pt),
    response="SELECT ...", reasoning_content="",
)
ctx.persist_to_json()
# -> ./workspace/.context/Run0_Sub0.json
```

下一轮（`run_id=1`）恢复历史。注意复用同一个 `options.workspace`，否则会去默认的
`~/.dataagent/<user>/<session>` 查找：

```python
ctx1 = ContextFactory.get_context(
    user_id="u1", session_id="s1", run_id=1, sub_id=0, options=options,
)
ctx1.restore_previous_runs(user_id="u1", session_id="s1", current_run_id=1, sub_id=0)
ctx1.register_query(query="继续上一轮", additional_files=[])
```

也可以省略显式 `restore_previous_runs`：`run_id > 0` 时，首次 `register_query` 会先自动恢复，
再分配新的 Query 编号，避免与历史节点重名。

读取轨迹 JSON：

```python
import json, networkx as nx
payload = json.load(open("workspace/.context/Run0_Sub0.json", encoding="utf-8"))
graph = nx.node_link_graph(payload, edges="edges")
```

## 给 LangGraph NL2SQL Agent 接入

完整生命周期（每轮 bind → 阶段装饰器/record_action → 富 SQL payload → finish/persist → reset）、
多轮恢复、压缩接入与并发注意事项见 **[docs/integration-nl2sql-agent.md](docs/integration-nl2sql-agent.md)**。

无需 LLM Key 的参考实现：

```bash
PYTHONUTF8=1 python examples/nl2sql_langgraph_agent/agent.py
# Windows 已创建 .venv 时也可用：
# PYTHONUTF8=1 ./.venv/Scripts/python examples/nl2sql_langgraph_agent/agent.py
# 生成 nl2sql_demo_workspace/.context/Run0_Sub0.json（含 validator→reflector 修复环）
```

## 测试与能力对照

```bash
python -m pytest -q
# 200 passed, 1 skipped（skip 为 DataAgent Flex YAML/厂商 MODEL 装配，属提取范围外）
```

- **设计原理与架构详解：[docs/design.md](docs/design.md)**（领域模型、DAG/指针、持久化恢复、压缩算法、NL2SQL 接入、扩展指南）
- 迁移进度与逐项来源：[docs/context-parity-matrix.md](docs/context-parity-matrix.md)
- 测试文件名/用例名与 DataAgent 规格保持一致；少量装配改为 `tmp_path` + 显式 `ContextInitOptions`，
  不依赖 DataAgent 的 ConfigManager/Runtime。
- 明确未搬：Flex planner 节点、完整 FlexAgent 两轮 ST、NL2SQL 六阶段 Agent 本体（仅移植其 context recorder 模式）。

## 目录（与 DataAgent 镜像）

```
src/agent_context/
  core/context/            # Context/IR/DAG/持久化/消息历史/Todo/可视化（14 个同名模块）
  core/flex/hooks/         # compression pruner、history_writer、portraiter、reference_rewriter ...
  core/managers/prompt_manager/  # Jinja2 PromptTemplate + context/planner md 模板
  core/workspace/catalog.py      # 框架内部路径判定（纯函数子集）
  utils/                   # compression_utils、messages_utils、runtime_paths、converter/ ...
  agents/nl2sql/context_recorder.py  # 同名 NL2SQL 录制器（不含 NL2SQL Agent）
  integrations/langgraph_nl2sql.py     # 原生 LangGraph 阶段装饰器（新增胶水）
```

## License

Apache-2.0。移植代码保留原始许可头；来源目录与修改说明见 [NOTICE](NOTICE)。
