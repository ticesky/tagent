# 模型 Provider 模块

## 1. 模块目标与不负责的范围

本模块以统一流式接口隔离模型供应商，并在任何外部请求前执行首轮 Egress Guard。它提供可重复测试的 Mock Provider 和基于 LangChain 的 Anthropic 兼容 Provider；不负责 Prompt 管理、模型路由、费用结算、工具执行、内容审核或完整企业 DLP。工具循环属于 Agent Runtime 的平台能力。

## 2. 主要组件及依赖关系

- `ModelProvider` 协议：统一能力、健康检查、计数和流式输出。
- `MockProvider`：开发、CI、延迟、失败与中断注入。
- `AnthropicProvider`：通过 LangChain 的 `ChatAnthropic` 适配兼容 Endpoint。
- `EgressGuard`：在外发前匹配私钥、Bearer Token、常见 API Key 和数据库连接串。
- Runtime：只依赖协议，不识别具体 SDK 响应类型。

## 3. API 或内部接口

```text
stream(messages, config) -> AsyncIterator[ModelDelta]
count_tokens(messages) -> TokenCount
healthcheck() -> HealthStatus
capabilities() -> ProviderCapabilities
```

`stream` 只产出规范化文本 Delta；内部可通过 LangChain 处理厂商 SDK 差异，但对上层仍保持同一条流式契约。Anthropic Provider 还暴露 `tools=true` 能力，表示 LangChain 适配器具备原生 tool calling 入口，但当前阶段的真实工具执行仍由平台侧工具循环承担。供应商错误映射为 `MODEL_TIMEOUT`、`MODEL_AUTH_FAILED`、`MODEL_RATE_LIMITED`、`MODEL_UNAVAILABLE`、`MODEL_PROTOCOL_ERROR`。健康检查不得把用户消息发给供应商。

## 4. 数据模型和状态机

Provider 本身无业务数据库状态。一次调用状态为：

```text
[准备] --Egress Guard 允许--> [连接中] --首块--> [流式中] --结束--> [完成]
   |                             |                 |
   +--阻断--> [DLP_BLOCKED]      +--错误----------+----> [失败]
                                                  |
                                           取消信号--> [已取消]
```

Mock 配置由每次运行读取并冻结，避免生成途中环境变化造成不可复现。

## 5. 正常流程字符图

```text
[Runtime messages]
        |
        v
[Egress Guard] --规则均未命中--> [Provider Registry]
                                         |
                              +----------+----------+
                              |                     |
                              v                     v
                         [Mock Provider]      [LangChain ChatAnthropic]
                              |                     |
                              +----------+----------+
                                         | 规范化 Delta
                                         v
                                     [Runtime]
```

## 6. 失败、取消和恢复流程字符图

```text
[Egress Guard]
    +--命中敏感规则--> [不发起网络请求]
    |                       |
    |                       +--记录 rule_id + 内容哈希
    |                       +--Run failed: DLP_BLOCKED
    |
[Provider.stream]
    +--超时/5xx/限流/SDK异常--> [规范化错误] --> [Runtime 终止本次执行]
    +--取消信号-------> [关闭响应流] --> [Runtime 保存部分草稿]
    +--协议异常-------> [MODEL_PROTOCOL_ERROR]

[Worker 恢复] --> [重新做 Egress Guard 并从头调用]
```

首轮不在 Provider 内透明续写，因为无法证明供应商已生成的具体位置；瞬时中断由 Celery 重试，Runtime 覆盖草稿并从头调用。

## 7. 权限、安全、并发和幂等规则

- DLP 在序列化请求前执行。命中时只记录规则编号、不可逆内容哈希、Run ID 和时间，绝不记录敏感原文或邻近文本。
- 规则至少覆盖 PEM 私钥头、`Authorization: Bearer` 形态、常见 `sk-`/云厂商 Key 和带密码的数据库 URI。
- API Key 只从环境读取，不能进入任务、Checkpoint、事件、错误响应或健康检查输出。
- 自定义 `ANTHROPIC_BASE_URL` 必须由部署管理员配置；本轮不接受用户输入 URL。生产环境限定 HTTPS。
- HTTP 客户端设置连接与总超时，并限制响应大小；日志对请求头与正文默认关闭。
- Provider 对调用无幂等承诺；业务幂等由 Run 租约、状态锁与草稿覆盖规则承担。

## 8. 配置项

| 配置 | 默认值 | 说明 |
| --- | --- | --- |
| `MODEL_PROVIDER` | `mock` | `mock` 或 `anthropic` |
| `MOCK_MODEL_DELAY_MS` | `30` | 每块延迟 |
| `MOCK_MODEL_FAIL_AFTER_CHUNKS` | `0` | 大于 0 时在指定块后失败 |
| `MOCK_MODEL_INTERRUPT_AFTER_CHUNKS` | `0` | 大于 0 时在指定块前模拟连接中断 |
| `ANTHROPIC_BASE_URL` | 官方地址 | 兼容 Endpoint 根地址 |
| `BASE_URL` | 官方地址 | `ANTHROPIC_BASE_URL` 的兼容别名 |
| `ANTHROPIC_API_KEY` | 空 | Anthropic 模式必填 |
| `API_KEY` | 空 | `ANTHROPIC_API_KEY` 的兼容别名 |
| `ANTHROPIC_MODEL` | 部署指定 | 模型名 |
| `AGENT_MODEL` | 空 | 可写成 `anthropic:Claude Sonnet 4.6` 这种组合格式 |
| `ANTHROPIC_TIMEOUT_SECONDS` | `60` | 总超时 |

## 9. 测试场景

- Mock 正常 Delta 顺序、延迟、指定块失败、超时和取消。
- 两个 Provider 均满足协议契约，能力结果稳定。
- Anthropic SSE 分片、未知字段、错误状态、连接中断与空响应解析。
- 四类敏感信息真阳性和常见代码片段误报回归。
- DLP 命中时确认没有任何外部 HTTP 调用，日志只有规则号与哈希。
- API Key 不出现在异常、事件、Checkpoint 和测试快照中。

## 10. 当前限制和后续扩展点

首轮仅支持文本消息、Mock 与 LangChain 适配的 Anthropic 兼容 API；Token 计数可使用供应商近似算法，不作为计费依据。后续可增加模型路由、视觉输入、原生工具调用、重试预算和完整结构化 DLP，但仍维持统一协议。
