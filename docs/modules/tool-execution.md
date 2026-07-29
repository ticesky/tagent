# 工具执行模块

## 1. 模块目标与不负责的范围

本模块把“模型回答之前/之后的可控外部动作”收进统一工具循环，首轮只实现安全的 `calculator`，用于验证 `tool.*` 事件、审批阻断、取消、超时、DLP 和审计闭环。它负责工具识别、执行、结果回灌和工具状态推送；不负责 Skill、MCP、远程 HTTP 工具市场、浏览器自动化、长期记忆或 RAG。

## 2. 主要组件及依赖关系

- `apps/agent-worker/src/tagent_agent_worker/tools.py`：工具注册、指令解析、安全计算器和结果回灌上下文。
- `apps/agent-worker/src/tagent_agent_worker/tasks.py`：把工具循环插入 Run 主链路，负责事件、Checkpoint、取消和 DLP。
- `packages/event-contracts`：`tool.*` 与 `approval.required` 的事件信封和 payload Schema。
- `apps/web/src/runReducer.ts`：把工具状态合并到前端草稿与展示状态。
- `apps/web/src/App.tsx`：在聊天页渲染工具状态。

## 3. API 或内部接口

```text
detect_tool_call(run_id, content) -> ToolCall | None
run_tool(tool_call, timeout_seconds) -> ToolResult
build_tool_result_context(original_content, tool_call, result) -> Message
preview_tool_arguments(arguments) -> string
```

首轮只识别显式 `calculator` 指令；真实模型原生 tool calling 后续再接 LangChain 事件流，不改本模块的事件边界。

## 4. 数据模型和状态机

### 事件

```text
tool.requested
tool.started
tool.completed
tool.failed
approval.required
```

### 状态机

```text
[待识别]
    |
    +--命中 calculator --> [tool.requested]
                               |
                               +--需要审批 --> [approval.required] -> [tool.failed]
                               |
                               +--允许执行 --> [tool.started]
                                                     |
                                                     +--成功 --> [tool.completed]
                                                     |
                                                     +--超时/失败/DLP --> [tool.failed]
```

### Checkpoint

```text
before_tool
tool_started
tool_failed
tool_dlp_blocked
tool_blocked
after_tool
```

## 5. 正常流程字符图

```text
[用户消息]
    |
    +--平台识别 calculator 指令
    v
[tool.requested]
    |
    +--低风险且未强制审批
    v
[tool.started]
    |
    +--安全计算器执行
    v
[tool.completed]
    |
    +--工具结果回灌到模型上下文
    v
[LangGraph / Provider]
    |
    v
[message.delta / message.completed]
```

## 6. 失败、取消和恢复流程字符图

```text
[tool.started]
    +--取消信号到达------------------> [立即停止后续模型调用]
    |                                     |
    |                                     +--run.cancelled
    |
    +--参数非法/未知工具/超时---------> [tool.failed]
    |                                     |
    |                                     +--run.failed
    |
    +--工具结果命中 DLP---------------> [tool.failed]
                                          |
                                          +--run.failed
                                          +--只写规则编号和内容哈希

[approval.required]
    |
    +--当前无人工审批接口--------------> [tool.failed]
                                          |
                                          +--run.failed
```

工具事件本身会先落 MySQL，再发布到 Redis Stream；刷新恢复时优先重放历史事件，必要时由 `run.snapshot` 和 `message.snapshot` 覆盖客户端草稿。

## 7. 权限、安全、并发和幂等规则

- 只允许低风险工具自动执行；非低风险工具或强制审批模式必须阻断。
- 工具调用 ID 使用 `run_id + 工具名 + 参数` 稳定派生，保证重试时事件更容易审计和去重。
- 工具结果在回灌模型前再次做出站 DLP，命中时不写原文，只写规则编号与内容哈希。
- 工具事件和 Checkpoint 都属于审计事实，不能只依赖前端草稿。
- 取消优先级高于继续生成；工具返回后若已取消，直接终止，不拼接后续模型输出。
- 安全注释重点写“为什么要这么拦”，不要把敏感原文写进日志、事件或 Checkpoint。

## 8. 配置项

| 配置 | 默认值 | 说明 |
| --- | --- | --- |
| `TOOL_EXECUTION_ENABLED` | `true` | 是否启用本地工具循环 |
| `TOOL_TIMEOUT_SECONDS` | `10` | 单次工具执行超时 |
| `TOOL_REQUIRE_APPROVAL` | `false` | 强制所有工具先走审批阻断 |

## 9. 测试场景

- `calculator` 指令解析、稳定 `tool_call_id` 与安全表达式计算。
- 未知工具、非法字符、除零、超大幂运算和超时。
- 工具结果命中 DLP 时只记录规则编号与哈希。
- `approval.required` 与 `tool.failed` 的事件顺序。
- 取消发生在工具前、工具中、工具后时的终态一致性。
- Mock Provider 能读取工具结果上下文，但不会泄露原始工具指令。

## 10. 当前限制和后续扩展点

首轮工具循环是平台侧受控实现，不是完整的 LangChain 原生 tool calling；这样能先把取消、审计、DLP 和恢复语义做稳。后续会在保持同一事件信封的前提下接入 Skill、MCP、远程工具和更细粒度的审批流。
