# 企业版 Agent 差距归档

归档日期：2026-07-30  
归档口径：对照最初“企业级 Web Agent 平台”设想，记录当前仓库已经实现、部分实现和仍未实现的能力边界。本文按迁移前最终代码快照固化，不替代下一轮实施计划。

## 1. 结论摘要

当前项目已经从“单 Agent 基础聊天闭环”推进到一个可本地运行的企业版雏形：认证、会话、Run、SSE、任务投递、模型 Provider、工具循环、MCP、Skill、长期记忆、短期摘要、上下文压缩和历史原文精确检索都已经形成基础闭环。

距离最初设想的完整企业版 Agent，主要差距集中在以下几类：

- 多 Agent 创建、绑定、版本管理和按用户选择。
- RAG / 知识库检索。
- 工具、Skill、MCP 的复杂人工审批流和结果未知处理。
- 企业身份体系，例如 SSO、MFA、用户管理页面和更细 RBAC。
- 生产级运维闭环，例如版本化迁移、自动备份、PITR、监控告警和审计检索。
- 更完整的治理能力，例如 MCP 凭据轮换、组织 allowlist 工作台、Skill 发布审批 / 回滚 / 灰度、长期记忆候选审核与敏感分级。

当前能力版图可以概括为：

```text
[React Web]
     |
     v
[BFF 认证 / CSRF / Session]
     |
     v
[Agent API: Thread / Message / Run / SSE / 管理接口]
     |
     v
[Outbox / Dispatcher / Celery]
     |
     v
[Worker: Memory + History Retrieval + Skill + Tool + MCP + Provider]
     |
     v
[MySQL 事实存储 + Redis 实时流 / 任务队列]
```

尚未完成的企业版外围闭环大致是：

```text
                 [多 Agent 管理]
                       |
[企业身份 / 组织权限]--+--[Agent 版本 / 配置 / 绑定]
                       |
              [审批 / 审计 / 治理]
                       |
          +------------+------------+
          |                         |
        [RAG]              [生产运维与监控]
```

## 2. 已完成

### 2.1 工程基座与本地运行

已具备 pnpm Workspace、Python uv 工程、React、NestJS/Fastify、FastAPI、LangGraph、Celery、MySQL、Redis 和 Docker Compose 纵向切片。默认 Mock Provider 可在没有外部模型密钥时跑通聊天。

相关文档：

- [系统架构](../architecture.md)
- [本地开发指南](../development.md)
- [运维手册](../operations.md)

### 2.2 本地认证与安全入口

已实现 BFF 独占认证边界，包括本地账号、`admin` / `user` 角色、Argon2id 密码哈希、不透明 Session Cookie、CSRF、Origin 校验、登录失败锁定、内部短期 JWT，以及 Python 服务侧资源所有权复验。

当前边界是“本地账号体系”，不是企业 SSO。

相关文档：

- [本地认证模块](../modules/authentication.md)

### 2.3 会话、消息、Run 与 SSE 恢复

已实现 Thread、Message、Run 的创建和查询，Run 创建幂等键、同一 Thread 单活动 Run、Outbox 原子写入、SSE 事件信封、断线重放、Snapshot 覆盖恢复、取消和终态一致性。

相关文档：

- [会话、消息与 Run 模块](../modules/conversation-and-run.md)
- [SSE 事件模块](../modules/sse-events.md)
- [任务投递模块](../modules/task-dispatch.md)

### 2.4 Agent 运行时与模型 Provider

已实现唯一通用 Agent 的 Worker 运行时，包括 LangGraph 节点边界、租约领取、Checkpoint、草稿覆盖、取消检查、失败终态、Mock Provider、基于 LangChain 的 Anthropic 兼容 Provider，以及出站前基础 DLP / Egress Guard。

相关文档：

- [Agent 运行时模块](../modules/agent-runtime.md)
- [模型 Provider 模块](../modules/model-provider.md)

### 2.5 工具循环

已实现平台侧受控工具循环，当前支持内置 `calculator` 和 MCP 工具包装。工具事件包括 `tool.requested`、`tool.started`、`tool.completed`、`tool.failed` 和 `approval.required`，并接入超时、取消、DLP 和审计边界。

相关文档：

- [工具执行模块](../modules/tool-execution.md)

### 2.6 MCP 基础协议与企业增强

已实现 MCP `stdio` 与 `streamable_http` 基础客户端能力，覆盖 `initialize`、`notifications/initialized`、`tools/list` 和 `tools/call`。企业增强层已提供管理员管理 API、凭据加密托管、默认 SSRF 防护、连接池、工具缓存和熔断。

相关文档：

- [MCP 模块](../modules/mcp.md)
- [MCP 企业增强模块](../modules/mcp-enterprise.md)

### 2.7 Skill 三类运行时与简化管理

已实现 `system`、`org`、`user` 三类 Skill，运行时按 `user > org > system` 覆盖，支持文件开发模式和 MySQL 存储。管理侧已提供列表、创建、编辑、校验、启停和删除的简化闭环，前端使用 textarea 编辑 `SKILL.md`。

相关文档：

- [Skill 运行时模块](../modules/skill-runtime.md)
- [Skill 简化管理模块](../modules/skill-management.md)

### 2.8 长期记忆、短期摘要与上下文压缩

已实现用户长期记忆 CRUD、自动抽取、DLP 阻断、内容哈希去重、会话短期摘要和模型调用前上下文压缩。压缩只影响发给模型的上下文，不删除 `messages` 表完整历史。

相关文档：

- [记忆与上下文压缩模块](../modules/memory-and-context.md)

### 2.9 历史原文精确检索

已实现基于 MySQL 派生索引的历史原文精确检索 v1：从 `messages` 和工具完成事件中抽取代码、配置、报错、决策、URL、端口、模型名等高价值片段，写入 `history_search_index`；模型调用前按历史指代触发召回，经过组织 / 用户 / 会话 / 状态 / DLP / 最近消息去重过滤后，只注入少量安全 snippet。召回审计写入 `history_retrieval_events`，并通过 `history.retrieved` 事件给前端展示调试信息。

当前边界是“聊天历史原文检索”，不是知识库 RAG；它不引入向量库，不重复保存长期记忆和会话摘要。

相关文档：

- [历史原文精确检索模块](../modules/history-retrieval.md)

### 2.10 Web 主链路

已实现登录、退出、会话列表、新建会话、历史消息加载、发送、流式回复、停止生成、刷新恢复、断线重连、工具状态展示、Skill 状态展示、历史原文命中调试、我的记忆、Skill 简化管理和 MCP 管理入口。

相关文档：

- [Web 聊天模块](../modules/web-chat.md)

## 3. 部分完成

### 3.1 模型治理、路由与多模态

当前已有统一 Provider 协议、Mock 和 Anthropic 兼容实现，也保留了能力描述接口。但尚未完成企业级模型路由、多模型策略、成本控制、模型级配额、视觉 / 文件输入和更完整的原生 tool calling 编排。

当前状态：

```text
[Mock / Anthropic] 已完成
[统一 Provider 接口] 已完成
[模型路由 / 多模态 / 成本治理] 部分或未完成
```

### 3.2 OpenAPI 到 TypeScript 契约自动化

当前 FastAPI OpenAPI 已可导出，`api-contracts` 中存在 TypeScript 类型，事件契约也有 Zod Schema 和测试。但 API TypeScript 类型仍偏人工同步，尚未形成“OpenAPI 变更自动生成并 CI diff 阻断”的完整闭环。

### 3.3 浏览器级端到端测试

当前测试策略已覆盖 Python 单元测试、TypeScript 测试、事件契约和 Docker Compose 配置检查。Playwright 端到端测试因为本地环境复杂暂缓，不纳入当前默认验收。

### 3.4 DLP 与安全治理

当前已有 Egress Guard 和多处 DLP 阻断，覆盖私钥、Bearer Token、常见 API Key 和数据库连接串等高风险文本，并遵循“只记规则与哈希，不记原文”的原则。

仍未完成完整企业 DLP，包括：

- 结构化敏感信息识别。
- 分类分级与策略配置。
- 入站、存储、出站多阶段统一策略。
- 管理员可审计但不泄露原文的治理工作台。

### 3.5 审计与运维诊断

当前已具备认证审计、MCP 审计、记忆审计、Run 事件和结构化日志要求。仍缺少统一审计检索页面、审计导出、保留策略、生产告警和跨模块关联查询。

### 3.6 MCP 治理

当前 MCP 已具备加密凭据、SSRF 防护、连接池、缓存和熔断。仍未完成：

- 凭据轮换策略。
- 组织级 allowlist 工作台。
- 后台健康探测与可视化状态。
- MCP Server 安装、生命周期管理和复杂审批。

### 3.7 Skill 治理

当前 Skill 管理是简化闭环，适合开发和小范围使用。仍未完成：

- 发布审批。
- 版本 diff。
- 版本回滚。
- 灰度启用。
- 评分、市场和跨租户分发。
- 按 Agent 绑定 Skill。

### 3.8 长期记忆治理

当前长期记忆支持自动抽取和用户编辑 / 删除。仍未完成：

- 候选记忆审核。
- 记忆过期策略。
- 敏感记忆分级。
- 组织策略控制。
- 用户批量导出或迁移。

## 4. 未完成与后续

### 4.1 多 Agent 管理

当前系统仍是固定 `agent_key=general` 的唯一通用 Agent。尚未提供：

- Agent 创建、编辑、删除。
- Agent 与模型、Skill、工具、MCP、记忆策略的绑定。
- 用户选择自己的 Agent。
- Agent 版本、发布、回滚和灰度。
- 多 Agent 协作、委派或路由。

这是距离最初“用户可管理自己的 Agent”设想最大的能力差距之一。

### 4.2 RAG / 知识库检索

当前记忆、上下文压缩和历史原文精确检索都不是知识库 RAG。聊天历史原文已经具备 v1 召回能力，但尚未实现外部知识库检索闭环：

- 知识库向量 / 全文 / 混合检索索引。
- 文档上传、解析、切片和索引。
- 知识库权限隔离。
- 引用来源、召回审计和检索质量评估。

后续 RAG 应专注于知识库文档、企业资料、外部证据和引用来源；聊天历史原文召回继续由 `history_search_index` 这条链路演进，后续可再升级为 BM25 / embedding / hybrid search。

### 4.3 复杂审批流

当前 `approval.required` 事件可表达“需要审批”，但没有真正的人工审批 API 和页面闭环。尚未实现：

- 审批任务创建、领取、通过、拒绝。
- 审批超时与升级。
- 高风险工具 / MCP / Skill 的人工确认。
- 审批后恢复 Run 执行。
- 结果未知状态和人工补偿。

### 4.4 企业身份与用户管理

当前是本地账号和 CLI 管理用户，尚未实现：

- OIDC / SAML / 企业 SSO。
- MFA。
- 用户管理页面。
- 组织、团队、项目空间。
- 更细粒度 RBAC。
- Session 管理页面和强制下线。

### 4.5 生产级数据库迁移与备份恢复

当前使用启动建表机制支持本地空环境，不是生产迁移方案。尚未实现：

- Node 与 Python 的版本化迁移。
- 向前 / 向后兼容迁移流程。
- 自动备份编排。
- 时间点恢复（PITR）。
- 恢复演练自动化。

### 4.6 监控、告警和容量治理

当前有运维手册和日志规范，尚未实现完整可观测性平台。仍需：

- 服务指标、Run 指标、模型调用指标。
- Worker 租约、Outbox 堆积、Redis Stream 丢失告警。
- Provider 限流、超时、成本和错误率告警。
- 仪表盘与容量压测。
- 多用户并发基准和资源水位策略。

### 4.7 更完整的前端产品能力

当前 Web 是桌面优先文本聊天和轻量管理页。尚未实现：

- 附件、图片、语音、多模态输入。
- 消息编辑、分支、收藏、导出。
- 离线缓存和多窗口同步。
- RAG 知识库管理入口。
- 审批工作台。
- 更复杂工具、Skill 和 MCP 状态卡片。

## 5. 容易混淆的边界

### 5.1 记忆与 RAG 不是一回事

当前长期记忆和上下文压缩解决的是“让模型带着用户偏好与会话摘要继续对话”；历史原文精确检索解决的是“从用户聊天原文中找回少量代码、配置、报错和决策细节”；RAG 仍然是后续的“知识库文档证据检索”能力。

```text
[长期记忆]     适合：偏好、稳定事实、长期习惯
[会话摘要]     适合：压缩旧对话主线
[历史原文检索] 适合：聊天里出现过的配置、报错、代码片段、决定原文
[RAG]          适合：知识库文档、企业资料、外部证据和引用来源
```

### 5.2 MCP 已经通用，但治理还没完全企业化

当前 MCP 已能接入 `stdio` 和 `streamable_http`，也具备加密、SSRF 防护、连接池和熔断。但完整企业化还需要凭据轮换、组织 allowlist、健康探测、审批和运维工作台。

### 5.3 Skill 已有三类闭环，但不是完整 Skill 平台

当前 Skill 支持 `system`、`org`、`user` 三类和简化管理，足以验证运行时匹配和注入。但它还不是具备审批、市场、评分、灰度、回滚和按 Agent 绑定的完整 Skill 平台。

### 5.4 当前是单 Agent，不是 Agent 平台完成态

当前数据结构保留了 `agent_key` 和 `runtime_version`，但没有 Agent 管理 API 和页面。用户现在管理的是记忆、Skill 和 MCP 配置，不是管理多个独立 Agent。

## 6. 后续推进建议

如果继续按企业版路线推进，建议后续优先级为：

```text
第一优先级：多 Agent 管理 + Agent 配置绑定
      |
      v
第二优先级：RAG / 知识库检索
      |
      v
第三优先级：人工审批与结果未知状态
      |
      v
第四优先级：企业身份、审计、监控、备份与迁移
      |
      v
第五优先级：Skill / MCP / 记忆治理增强
```

该顺序不是新的强制计划，只是基于当前缺口的归档建议。真正实施前仍应按模块补充详细设计文档、字符流程图、接口、数据模型、测试场景和运维说明。

## 7. 参考文档

- [系统架构](../architecture.md)
- [本地认证模块](../modules/authentication.md)
- [会话、消息与 Run 模块](../modules/conversation-and-run.md)
- [Agent 运行时模块](../modules/agent-runtime.md)
- [工具执行模块](../modules/tool-execution.md)
- [MCP 模块](../modules/mcp.md)
- [MCP 企业增强模块](../modules/mcp-enterprise.md)
- [Skill 运行时模块](../modules/skill-runtime.md)
- [Skill 简化管理模块](../modules/skill-management.md)
- [记忆与上下文压缩模块](../modules/memory-and-context.md)
- [历史原文精确检索模块](../modules/history-retrieval.md)
- [模型 Provider 模块](../modules/model-provider.md)
- [SSE 事件模块](../modules/sse-events.md)
- [Web 聊天模块](../modules/web-chat.md)
- [测试策略与验收](../testing.md)
- [运维手册](../operations.md)
