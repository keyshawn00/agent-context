# Context 能力对等迁移矩阵（DataAgent → agent-context v1）

> 命名原则：内部路径/文件/类/函数/测试 **1:1 镜像** DataAgent，仅根包前缀 `dataagent` → `agent_context`。
> 分支：`release/1.0-context-engine`；旧 async DB/事件内核冻结于 git tag `v0.6.0`。
> 状态：⬜ 未开始 / 🟡 进行中 / ✅ 完成并测试 / ➖ 本期 deferred（需在备注说明）。
>
> **注意（2026-12-30）**：下方表格是 M1 开始时的初始计划快照，未随各阶段完成情况逐项回填；
> 判断当前交付状态请以“进度日志”、README、CHANGELOG 和实际测试为准。

## M1 — NL2SQL Agent 接入最小可用（阶段 1–3，首要里程碑）

| # | 能力 | 镜像目标路径（`src/agent_context/...`） | 规格测试（镜像到 `tests/...`） | 状态 |
|---|---|---|---|---|
| 1 | Context 门面 / ContextFactory 四元组 / Options | `core/context/context.py` | `ut/context/test_context_factory_lifecycle.py`、`test_agent_context_requirements.py` | ⬜ |
| 1 | ContextState 状态袋 | `core/context/context_state.py` | （经上下文测试覆盖） | ⬜ |
| 2 | 10 类 IR + NODE_REGISTRY + IRManager + history | `core/context/context_ir.py` | `ut/context/test_data_node_crud.py` | ⬜ |
| 3 | TrajectoryEditor（注册/边推断/指针/修改双写） | `core/context/trajectory_editor.py` | `ut/context/test_context_trajectory.py` | ⬜ |
| 4 | TrajectoryNavigator（剪枝/血缘/下一数据节点/复盘） | `core/context/trajectory_navigator.py` | `ut/context/test_context_trajectory.py` | ⬜ |
| 4 | action-plan 匹配纯函数 | `core/context/util.py` | （随迁移） | ⬜ |
| 5 | JSON 快照 / meta / 跨 run 恢复 + continues_to 桥 | `core/context/context_persistence.py` | `ut/context/test_context_persistence.py` | ⬜ |
| 7 | 消息序列化 / 清洗 / 分轮统计 | `core/context/message_history.py` | `ut/context/test_message_history_usage.py`（32） | ⬜ |
| 8 | 消息紧凑格式化 | `core/context/flex_context_formatting.py` | （压缩测试间接覆盖） | ⬜ |
| 9 | Todo/Plan 队列 | `core/context/todolist_manager.py` | `ut/context/test_todolist.py` | ⬜ |
| 10 | 文件/表格/hash/路径安全 | `core/context/utils_context_filesystem.py` | `ut/context/test_utils_context_filesystem.py` | ⬜ |
| 12 | 双水位压缩 / 窗口选择 / LLM 折叠 | `utils/compression_utils.py` + `core/managers/prompt_manager/templates/context/fold_messages.md` | `ut/test_layered_context_compression.py`(5)、`ut/test_compression_infer.py`(9) | ⬜ |
| 13 | 消息文件存储 / 审计流水 | `core/flex/hooks/history_writer.py` | （新增往返测试） | ⬜ |
| 13 | 历史恢复 / 子 agent 隔离规则 | `core/flex/hooks/agent_turn.py` | （新增策略测试） | ⬜ |
| 13 | pruner 核心 | `core/flex/hooks/pruner.py` | 压缩测试 | ⬜ |
| 14 | Jinja2 PromptTemplate + 7 context 模板 | `core/managers/prompt_manager/template.py`、`templates/context/*.md` | 模板渲染快照测试 | ⬜ |
| 15 | record_message / 消息工厂 / 工具结果截断 | `utils/messages_utils.py` | （新增 record_message 契约测试） | ⬜ |
| 20a | NL2SQL 录制器（同名镜像） | `agents/nl2sql/context_recorder.py` | `integrations/test_nl2sql_recorder_contract.py` | ⬜ |
| 20b | LangGraph 阶段适配胶水 | `integrations/langgraph_nl2sql.py`（新命名例外） | 契约测试 | ⬜ |
| 20c | 参考 NL2SQL LangGraph agent + 接入文档 | `examples/nl2sql_langgraph_agent/`、`docs/integration-nl2sql-agent.md` | 干净 venv 按文档跑通 | ⬜ |

## M2 — 完整上下文体验（阶段 4）

| # | 能力 | 镜像目标路径 | 规格测试 | 状态 |
|---|---|---|---|---|
| 11 | pyvis DAG HTML 可视化 | `core/context/context_viz.py`、`core/context/utils_context_trajectory.py`（`viz` extra） | HTML smoke | ⬜ |
| 19 | ContextVar 运行时作用域 | `core/framework_adapters/runtime/context.py` | 作用域测试 | ⬜ |
| 19 | ToolExecutionContext 注入 | `actions/tools/context.py` | `ut/tools/test_tool_execution_context*.py` | ⬜ |
| 6 | 异步 LLM 画像 / 失败状态推断 | `core/context/context_profiling.py` | fake LLM 测试 | ⬜ |

## M3 — 记忆 / 指代 / 数据 IR（阶段 5，最重耦合，可 deferred）

| # | 能力 | 镜像目标路径 | 规格测试 | 状态 |
|---|---|---|---|---|
| 16 | 用户/会话画像 + MEMORY.md | `core/flex/hooks/portraiter.py`、`memory_indexer.py` | `ut/flex/hooks/test_portraiter_disabled.py` | ⬜ |
| 17 | 跨轮指代消解/query 改写 | `core/flex/hooks/context_reference_rewriter.py` | `ut/flex/hooks/test_context_reference_rewriter.py`(43)、`st/flex/test_context_reference_rewriter_two_turn.py`(2) | ⬜ |
| 18 | 数据 IR 转换管道（`data` extra） | `utils/converter/result_ir_converter.py`、`ir_message_consumer.py`、`graph_summary.py`、`ir_converter_constants.py` | `ut/converter/test_result_ir_converter.py`、`test_ir_message_consumer.py` | ⬜ |
| 14b | Planner 模板/通用装配 | `core/managers/prompt_manager/templates/planner/*.md`、`core/flex/utils/planner_prompt_builder.py` | `ut/test_planner_prompt_builder.py` | ⬜ |

## 合规与发布

- [ ] LICENSE（Apache-2.0）已复制
- [ ] NOTICE 已写明 DataAgent 来源与移植目录
- [ ] 每个复制文件保留 Apache 头
- [ ] `.venv-extract` 独立环境安装成功
- [ ] `pytest -q` 全绿（镜像规格测试集）
- [ ] 黄金对照：同操作序列在 DataAgent 与新包产出规范化等价 `Run0_Sub0.json`
- [ ] README / CHANGELOG / `docs/integration-nl2sql-agent.md` 完成
- [ ] `python -m build` wheel 含 md 模板、LICENSE、NOTICE

## 进度日志

### 2026-12-29 — 阶段 0 + 阶段 1 核心镜像完成

- 本地 annotated tag `v0.6.0` 冻结旧 async 事件存储线（未推送）；分支 `release/1.0-context-engine` 上移除 v0.6 源码/旧测试（git 历史与 tag 可恢复）。
- 镜像 `dataagent/core/context/` 全部 14 个 .py 到 `src/agent_context/core/context/`，`dataagent.`→`agent_context.` 机械替换；文件名/类/函数/契约保持原名。
- 补齐解耦层：`core/managers/llm_manager.py`（可注入 `set_default_llm`，未配置仅在真正调用 LLM 时报错）、`core/managers/action_manager.py` 类型桩、`core/utils/performance.py` no-op、`utils/log.py`(loguru)、`config/allow_paths.py` 等价函数、包 `__init__.py`。
- 镜像依赖文件：`utils/runtime_paths.py`、`utils/constants.py`、`utils/env_utils.py`、`utils/converter/ir_converter_constants.py`、`core/managers/prompt_manager/{template.py,__init__.py,templates/}`。
- 镜像 `agents/nl2sql/context_recorder.py`（同名 NL2SQL 录制器，M1 接入契约组件）。
- 测试：镜像 `tests/ut/context/` 9 个文件 + `ut_data/`；`test_agent_context_requirements.py` 移除未使用的 `BaseNode` 死代码；`test_todolist.py` 用 YAML dict 鸭子类型替代 `ConfigManager`（仍测 `build_context_init_options`）。
- **结果：`.venv-extract` 中 `pytest tests/ut/context -q` → 61 passed**；端到端冒烟通过（register/persist 生成 `Run0_Sub0.json` node-link；新 run `restore_previous_runs` 恢复 run 0，节点 `Query(query00000)/Action(action00000)/Response(response00000)`）。
- 下一步：阶段 2（compression/message history 已部分随包，补 compression_utils、history_writer/agent_turn/pruner 与 14 个压缩测试）与 M1 接入件（LangGraph 装饰器、`examples/nl2sql_langgraph_agent/`、`docs/integration-nl2sql-agent.md`、录制器契约测试）。

### 2026-12-29 — 旧版本清理 + 阶段 2 压缩链路完成

- 清理仓库内旧版本遗留：删除旧 `.venv/`（约 118M）、`build/`、`.pytest_cache/`、v0.6 运行库 `agent_context.db`/`demo_sales.db`、残留根 `migrations/`、`__pycache__`；`git rm` 两份过时的 v0.6 中文手册（tag `v0.6.0` 与 main 历史仍可查）。
- 镜像 `utils/compression_utils.py`、`core/flex/hooks/pruner.py`（解耦：移除 `cbb.runtime.Runtime`/`FlexState` 顶层依赖改为 `Any`；`get_context_for_flex_state` 改为可 monkeypatch 的延迟桥）、`utils/converter/ir_message_consumer.py`（pruner 的 IR candidate 依赖）。
- 修复镜像点：`runtime_paths.dataagent_package_root()` 的包锚字符串 `resources.files("dataagent")` → `"agent_context"`（函数名按镜像保留）。
- 镜像测试 `tests/ut/test_layered_context_compression.py`(5)、`tests/ut/test_compression_infer.py`(9)，**14 passed**；全量 **75 passed**（61 context + 14 compression）。
- 待办 M1：`history_writer/agent_turn` 镜像、`record_message` 镜像、`integrations/langgraph_nl2sql.py`、`examples/nl2sql_langgraph_agent/`、`docs/integration-nl2sql-agent.md`、`tests/integrations/test_nl2sql_recorder_contract.py`。
- 待用户确认：仓库**外** `D:/work/java/vs-projects/` 下的旧发布包（`Agent_Context_v0.5.0_*`、`agent-context-v0.5.0*.zip`、`agent-context-v0.6.0/`、`agent-context-v0.6.0*.zip`、`agent-context.zip`）是否删除（不在 git 内、不可逆，可从 GitHub releases 重新下载）；`dataagent-br_release_1230.zip` 属 dataagent 不动。**用户 2026-12-29 指示：仓库外文件先不用管。**

### 2026-12-29 — M1 接入交付完成（NL2SQL Agent 可接入）

- 镜像 `utils/messages_utils.py`（`record_message`/消息工厂/`truncate_tool_result`，693 行）+ 其依赖 `utils/parsing_utils.py`；导入冒烟通过。
- 新增 LangGraph 胶水 `integrations/langgraph_nl2sql.py`：`record_graph_stage(node_name, recorder=None)` 同步/异步节点装饰器，经 `_CURRENT_RECORDER` ContextVar 自动解析录制器，录制异常不阻断图。
- 新增契约测试 `tests/integrations/test_nl2sql_recorder_contract.py`（3 用例）：成功路径 Query+4 阶段 Action(`triggers`)+Response(`has_response`) 共 6 节点、失败路径仍落盘且无 Response、装饰器自动录制；**全量 78 passed**。
- 新增可运行参考 agent `examples/nl2sql_langgraph_agent/agent.py`（无 LLM，脚本化 perceptor/generator(错误 product)/validator/reflector 修复 product_name/validator/executor），实跑通过，产出 `nl2sql_demo_workspace/.context/Run0_Sub0.json`：9 节点（含 validator 两次 + reflector 修复环 + 富 `sql_trace`），边语义 `triggers/produces/has_response` 正确；产物目录已 gitignore。
- 新增 `docs/integration-nl2sql-agent.md`：安装、5 分钟运行、命名对照表、生命周期接入（recorder bind/finish/reset、装饰器/显式记录、富 payload 约定、record_message）、多轮恢复、压缩、单机并发注意、验收清单。
- M1 遗留小项：`core/flex/hooks/history_writer.py`/`agent_turn.py` 薄封装未镜像（文档当前直接用 `core/context/message_history.py` 的文件函数，能力不缺）；阶段 4（viz/runtime 作用域）、阶段 5（portraiter/reference/converter 剩余、planner 模板）未做。

### 2026-12-29 — 阶段 5 完成（记忆 / 指代改写 / 数据 IR / Planner 装配镜像）

- 镜像 `core/flex/hooks/portraiter.py`（解耦 cbb/FlexState 为 Any；`test_portraiter_disabled.py` 1 passed）、`memory_indexer.py`（导入冒烟）。
- 镜像 `core/flex/hooks/context_reference_rewriter.py`（1163 行算法主体与全部类/函数名保留）+ 43 规格测试：新增兼容层 `core/workspace/catalog.py`（纯函数 `is_framework_internal_artifact_path` + 同名 markers）、`core/cbb/runtime.py`、`core/flex/workflow/state.py`、`core/flex/utils/context_from_state.py`、`core/flex/hooks/registry.py` + `utils/import_utils.py`。
- Windows 粗时钟修复：`_build_candidate_sort_key` 同微秒平局时 recent 顺序用 `_ReverseNodeId` 按 node_id 倒序（固定宽度 label 等价最新优先），消除 `test_collect_candidates_*` 在 Windows 的时间戳碰撞 flaky；Linux 时间戳不同时行为不变。
- 唯一 skip：`test_default_yaml_context_reference_rewriter_uses_actor_loop_llm` 属 Flex YAML/厂商 MODEL 装配（`flex_runtime_from_config` + `flex_default_configs.yaml`），在提取范围外，已在测试内注明，上游规格保留于 DataAgent。
- 镜像 `utils/converter/result_ir_converter.py`、`graph_summary.py` 与 `tests/ut/converter/` 两个规格文件（**74 passed**）；镜像 `core/flex/utils/planner_prompt_builder.py` 与 planner 3 个 md（改写器测试在导入期使用 `_build_planner_system_and_user_messages`）；其专属 `tests/ut/test_planner_prompt_builder.py` 因 4 个用例依赖明确排除的 `core/flex/nodes/planner.Planner` 运行时节点，副本已移除（上游保留）。
- 移除 `tests/st/flex/test_context_reference_rewriter_two_turn.py` 副本：依赖完整 `core/flex/agent.py FlexAgent`（排除的运行时）；两轮算法已由 42 个单测覆盖。
- **全量 `pytest -q`：196 passed, 1 skipped。**
- 阶段 6 待办：README/CHANGELOG 重写、wheel 打包校验（md/LICENSE/NOTICE 入包）、最终矩阵勾选。

### 2026-12-29 — 阶段 6 完成，v1.0.0a0 抽取收尾

- README 重写为 v1 定位/特性/安装/快速开始/NL2SQL 接入指引；CHANGELOG 记录 1.0.0a0 全部镜像能力与测试数，pre-1.0 指向 tag `v0.6.0`。
- wheel 构建成功：`agent_context-1.0.0a0-py3-none-any.whl`，86 个条目；核验 `context_ir.py`、`fold_messages.md`、`planner/system.md`、`NL2SQLContextRecorder`、`context_reference_rewriter.py`、LICENSE、NOTICE 均入包。
- 最终测试：**196 passed, 1 skipped**（skip = Flex YAML/厂商 MODEL 装配，范围外）。
- 未做/范围外（上游保留，不阻塞 v1）：完整 FlexAgent 两轮 ST、`flex.nodes.planner.Planner` 专属 4 个测试、Flex YAML MODEL 配置测试、NL2SQL 六阶段 Agent 本体、REST/ConfigManager/LLM 厂商接入。
- 待用户决定：是否 push 分支/tag、是否合并到 main 并发布 1.0.0a0/rc1；当前全部提交仅在本地。

### 2026-12-30 — 恢复顺序与打包依赖修复

- `register_query` 在 `run_id > 0` 且尚未 restore 时自动先恢复历史，避免 query-first 与历史
  `Query(query00000)` 冲突；新增 query/restore 两种顺序的 `continues_to` 回归测试。
- `pandas` 改为表格读取时惰性导入，核心安装不再因缺少 `data` extra 而无法导入 Context；
  新增屏蔽 pandas 的导入测试。
- 修正 README 跨轮示例漏传 workspace、接入指南异常路径 `finish()` 示例和本地虚拟环境路径。
- 补齐 `py.typed`；全量 **200 passed, 1 skipped**。

## 备注

- DataAgent 侧权威设计文档：`dataagent/docs/zh/design_doc/Context_Module_Design.md`（其中 RDB 表描述在上游代码未落地，勿作为已实现能力）。
- v0.6 async 事件存储（engine/tracker/navigator/checkpoint/Alembic/PG）不在 v1 主线；需要时从 tag `v0.6.0` cherry-pick 为可选后端。
