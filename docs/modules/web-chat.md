# Web 聊天模块

## 1. 模块目标与不负责的范围

本模块提供登录、会话列表、历史消息、发送、流式回复、停止、断线重连、刷新恢复、工具/MCP/Skill 状态展示、历史原文命中调试、我的记忆、Skill 简化管理和 MCP 管理。它不提供 Agent 管理、用户管理、复杂审批、RAG 知识库、消息编辑、长期本地归档或离线发送。

## 2. 主要组件及依赖关系

```text
[LoginPage]

[ChatLayout]
    +--[ThreadSidebar]
    +--[MessageList]
    |     +--[UserMessage]
    |     +--[AssistantMessage]
    +--[ToolTimeline]
    +--[SkillTimeline]
    +--[HistoryTimeline]
    +--[Composer]
    +--[RunStatus]
```

TanStack Query 管理用户、会话、消息和 Run 查询；独立 Run Reducer 管理当前 SSE 连接、草稿、`lastSeq` 与终态。所有请求同源到 BFF。

## 3. API 或内部接口

Web 使用认证、Threads、Messages、Runs 和 SSE 接口，不直接调用 Agent API。`apiClient` 对改变状态的请求自动带 `X-CSRF-Token`，并使用 `credentials: include`。

Run Reducer 动作至少包含：

```text
hydrate(run, messages)
connecting(run_id)
event_received(envelope)
connection_lost(error)
snapshot_received(envelope)
reset()
```

未知事件由 Reducer 安全忽略；开发构建可记录其 `type`、`run_id`、`seq`，不得抛出渲染错误，也不显示空卡片。工具状态事件会单独合并到 `ToolTimeline`，Skill 状态事件会合并到 `SkillTimeline`，历史召回事件会合并到 `HistoryTimeline`；这些调试状态都不塞进消息列表里冒充聊天气泡。

## 4. 数据模型和状态机

```text
[未认证] --登录成功--> [已认证/无会话]
                            |
                            +--新建/选择--> [会话就绪]
                                               |
                                               +--发送--> [生成中]
                                                            |
                                         +------------------+------------------+
                                         |                  |                  |
                                         v                  v                  v
                                      [完成]              [失败]             [已停止]

[生成中] --断线--> [重连中] --重放/Snapshot--> [生成中或终态]
```

认证信息、消息正文和记忆正文仅存在内存、HttpOnly Cookie 和服务端，不写 `localStorage`、`sessionStorage` 或 IndexedDB。允许浏览器保存非敏感 UI 偏好时必须另行评审。

## 5. 正常流程字符图

```text
[用户输入]
    |
    +--生成 client_message_id + Idempotency-Key
    v
[POST /threads/{id}/runs]
    |
    +--乐观显示用户消息
    +--保存返回的 run_id（仅内存）
    v
[连接 SSE]
    |
    +--message.delta------> [追加助手草稿]
    +--message.snapshot---> [覆盖助手草稿]
    +--message.completed--> [消息完成]
    +--run.completed------> [停止连接并刷新查询]
```

刷新时先恢复登录态并重新获取 CSRF，再加载会话；如果当前内存没有选中会话，则优先选择带 `active_run_id` 的会话，否则选择最新会话。选中会话后加载历史消息，若存在活动 Run 则连接 SSE，Snapshot 负责补齐刷新期间的输出。

## 6. 失败、取消和恢复流程字符图

```text
[请求失败]
    +--401----------------> [清理 Query/Reducer 内存 -> 登录页]
    +--403 CSRF-----------> [提示刷新页面后重试]
    +--409 RUN_ACTIVE-----> [查询 active_run_id 并恢复流]
    +--429----------------> [显示限流提示和可用重试时间]
    +--模型失败-----------> [保留失败前草稿 + 可理解错误]

[点击停止] --> [POST cancel] --> [状态 cancelling]
                                      |
                                      +--继续接收 Snapshot
                                      +--run.cancelled 后终止流

[SSE 断线] --> [指数退避 + 抖动重连]
                    |
                    +--携带 Last-Event-ID
                    +--Snapshot 覆盖恢复

[页面刷新] --> [GET /me]
                    |
                    +--401----> [登录页，不提前请求 CSRF 或业务接口]
                    |
                    +--200----> [GET /csrf]
                                   |
                                   v
                           [加载会话列表]
                                   |
                    +--------------+--------------+
                    |                             |
              [发现 active_run_id]          [无活动 Run]
                    |                             |
                    v                             v
             [选中活动会话并接 SSE]       [选中最新会话]
```

本轮提交中禁用发送按钮；浏览器进程内的请求使用一组幂等键。页面在网络结果未知时不会自动重试 POST，后续将增加显式“使用原键重试”的交互。

## 7. 权限、安全、并发和幂等规则

- 不读取或持久化 Session Cookie；浏览器交给同源 Cookie 机制。
- 用户消息按纯文本渲染；如支持 Markdown，必须禁用原始 HTML、脚本和危险 URL。
- 提交期间禁用重复发送，同一会话有活动 Run 时 Composer 明确提示。数据库约束仍是最终防线。
- 一个发送意图生成一组稳定的 `Idempotency-Key` 与 `client_message_id`，直到服务器返回确定结果才释放。
- Reducer 按 `run_id + seq` 去重；Snapshot 只在其 `last_seq` 不早于本地序号时覆盖。
- 退出和 401 时清空 TanStack Query Cache、Reducer、输入框和内存 CSRF Token，避免不同用户共享页面数据。
- 面向用户的错误使用中文安全文案，详细堆栈只在已脱敏开发日志中出现。

## 8. 配置项

| 配置 | 默认值 | 说明 |
| --- | --- | --- |
| `VITE_API_BASE_URL` | `/api/v1` | 同源 API 前缀 |
| SSE 重连退避上限 | `30000ms` | 当前为代码常量 |
| 服务端消息上限 | `100000字符` | 前端不持久化正文，服务端最终校验 |

任何 `VITE_*` 都会进入浏览器包，禁止放模型密钥、JWT 密钥或数据库连接串。

## 9. 测试场景

- 登录、退出、会话新建/切换、历史消息和空状态。
- 发送、逐块显示、完成、模型失败、网络错误与限流文案。
- 页面刷新发现活动 Run 并恢复；SSE 断线携带游标重连。
- 重复、乱序、未知事件和 Snapshot 覆盖 Reducer 单元测试。
- 停止后保留部分内容且不出现完成态。
- 401 清空内存；消息正文和认证信息不进入任何浏览器持久存储。
- 组件测试覆盖已登录刷新重新获取 CSRF、活动会话恢复和未登录请求收敛；Playwright 留到后续环境稳定后补充。

## 10. 当前限制和后续扩展点

当前为桌面优先的单 Agent 文本聊天，不提供附件、语音、多窗口同步、离线缓存、复杂审批和 RAG 管理入口。工具与 Skill 状态只做只读展示；管理页是轻量表单，后续可继续映射更复杂的 `tool.*`、`approval.*` 与 `skill.*` 事件。
