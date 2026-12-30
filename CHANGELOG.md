# Changelog

## Unreleased

### Fixed

- `Context.register_query()` 在 `run_id > 0` 且尚未恢复历史时先自动恢复，再分配 Query label；
  修复“先注册 Query、后 restore”导致当前轮与历史轮共用 `Query(query00000)`、IR 重复跳过且缺少
  `continues_to` 桥接的问题。显式先 restore 的调用方式保持不变。
- `pandas` 改为 `load_table()` 内惰性导入，只安装核心依赖也可导入 `Context`；表格读取和数据 IR
  仍按需使用 `data` extra。
- README 跨轮示例补齐同一个 `ContextInitOptions.workspace`，避免误读默认 `~/.dataagent` 目录；
  接入指南统一恢复顺序，并修正异常/取消路径的 `finish()` 示例。
- 补齐 `py.typed` 标记；清理 `portraiter` 的重复导入/缺失类型名和 LangGraph 胶水的未使用导入。

### Tests

- 新增两种 query/restore 顺序的 `continues_to` 回归测试，以及屏蔽 pandas 后的 Context 导入测试。
- 全量 **200 passed, 1 skipped**。

## 1.0.0a0 — DataAgent context extraction rewrite (2026-12-29)

定位切换：从 v0.6 的 async 执行轨迹事件存储，重写为 **DataAgent context 子系统的同名镜像抽取版**
（根包 `agent_context`，内部路径/命名/文件格式与 DataAgent 一致）。旧 v0.6 代码与历史保留在 git tag
`v0.6.0`，不在 1.x 主线。

### Added / mirrored

- `core/context/` 14 个模块：`Context`/`ContextFactory`/`ContextInitOptions`、10 类 IR 与
  `NODE_REGISTRY`/`IRManager`、轨迹编辑/导航/剪枝/血缘、JSON 快照与跨 run 恢复、
  消息历史序列化/清洗/分轮统计、格式化、Todo、文件工具、pyvis 可视化、异步画像。
- 分层压缩：`utils/compression_utils.py`、`core/flex/hooks/pruner.py`、
  `utils/converter/ir_message_consumer.py`、`fold_messages.md` 等 7 个 context prompt 模板。
- 消息采集：`utils/messages_utils.py` 的 `record_message`（AIMessage→State+Action、ToolMessage 回填）、
  消息工厂与工具结果截断；`history_writer`/`agent_turn` 历史钩子。
- 记忆与指代：`portraiter`、`memory_indexer`、1163 行 `context_reference_rewriter`
  （通过端口/轻量兼容层去除 Runtime/FlexState/workspace catalog 重依赖）。
- 数据 IR：`result_ir_converter`、`ir_message_consumer`、`graph_summary`、常量（pandas extra）。
- Planner prompt builder + 3 个 planner 模板（供改写器/提示词装配使用）。
- 运行时：ContextVar 作用域、`ToolExecutionContext`、hooks registry、`context_from_state`。
- NL2SQL 接入：同名 `NL2SQLContextRecorder`、`integrations/langgraph_nl2sql.record_graph_stage`、
  无 LLM 参考 agent `examples/nl2sql_langgraph_agent/`、`docs/integration-nl2sql-agent.md`。

### Changed / hardening

- 解耦 DataAgent 单例与运行时：可注入 `llm_manager.set_default_llm`、`runtime_paths` 包锚改为
  `agent_context`、`attribute_calls` no-op、`allow_paths` 纯函数、action_manager 轻量包。
- Windows 粗时钟下同刻候选排序增加 node_id 倒序兜底，消除 recent 排序不确定性。
- 清理仓库内 v0.6 旧虚拟环境/build/数据库/缓存与过时手册（git 历史与 tag 可恢复）。

### Tests

- 镜像 DataAgent 规格测试并改写装配：context 61、compression 14、converter 74、
  reference rewriter 42（+1 个范围外 skip）、portraiter 1、viz smoke 1、NL2SQL 契约 3。
- 总计 **198 passed, 1 skipped**（skip 为 Flex YAML/厂商 MODEL 装配，属提取范围外；含审计阶段新增的 record_message/history_writer 回归测试）。

---

## Pre-1.0 history

v0.2–v0.6 的 async 事件存储 SDK 变更记录请查看 git tag `v0.6.0` 中的 `CHANGELOG.md`。
