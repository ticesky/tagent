# 开发迁移交接记录

归档日期：2026-07-30  
适用场景：工程迁移到另一台电脑后，不迁移 MySQL / Redis 数据，只保留代码、文档、规划和继续开发上下文。

本文记录的是工程交接所需的“决策依据、当前边界和下一步入口”。它不是内部推理流水账；涉及取舍的地方只保留可执行、可验证的工程结论。

## 1. 当前状态一句话

当前仓库已经完成单 Agent 企业版雏形：本地认证、会话 / Run / SSE、任务投递、模型 Provider、工具循环、MCP、Skill、长期记忆、短期摘要、上下文压缩、历史原文精确检索和 Web 主链路都已具备基础闭环；后续重点是多 Agent、知识库 RAG、审批、企业身份和生产治理。

```text
当前可继续开发的基线

[本地账号登录]
       |
       v
[Thread / Message / Run]
       |
       v
[Outbox / Celery / Worker]
       |
       v
[Memory + History Retrieval + Skill + Tool + MCP + Provider]
       |
       v
[SSE / Web 展示 / 刷新恢复]
```

## 2. 迁移前必须保留的内容

必须进入 Git 或随仓库迁移：

- 所有应用代码：`apps/`
- 所有契约代码：`packages/`
- 所有中文设计与归档文档：`docs/`
- Compose 与基础设施配置：`compose.yaml`、`infra/`
- Python / Node 工程配置：`pyproject.toml`、`pnpm-workspace.yaml`、锁文件、版本文件

不要进 Git，但新电脑需要重新准备：

- `.env` 真实配置
- 模型 `base_url`、`api_key`、模型名
- 本地随机密钥，例如 `SESSION_SECRET`、`INTERNAL_JWT_SECRET`、`CREDENTIAL_ENCRYPTION_KEY`

不需要迁移：

- MySQL 数据卷
- Redis 数据卷
- `node_modules`
- `.venv`
- 构建产物、测试缓存、Docker 镜像缓存

迁移关系图：

```text
[旧电脑仓库]
      |
      +--git commit / push -----> [新电脑 clone]
      |
      +--.env 手工复制/重建 ----> [新电脑本地配置]
      |
      +--数据库数据              [本次不迁移]
```

## 3. 迁移前建议提交点

当前有新增归档文档，迁移前建议形成一个明确快照提交和 tag：

```bash
git add .
git commit -m "chore: snapshot enterprise agent development state"
git tag dev-snapshot-2026-07-30
git push origin main --tags
```

如果担心新电脑暂时无法访问远端仓库，可以额外生成离线包：

```bash
git bundle create tagent-dev-snapshot-2026-07-30.bundle --all
```

新电脑可以用远端仓库恢复：

```bash
git clone <repo-url> tagent
cd tagent
git checkout dev-snapshot-2026-07-30
```

也可以用离线包恢复：

```bash
git clone tagent-dev-snapshot-2026-07-30.bundle tagent
cd tagent
```

## 4. 新电脑继续开发入口

优先阅读顺序：

```text
docs/README.md
      |
      v
docs/archive/enterprise-agent-gap.md
      |
      v
docs/archive/development-handoff-2026-07-30.md
      |
      v
docs/development.md
      |
      v
下一阶段对应的 docs/modules/*.md
```

给新电脑 Codex 的最小启动提示：

```text
请先阅读 docs/README.md、docs/archive/enterprise-agent-gap.md、
docs/archive/development-handoff-2026-07-30.md 和 docs/development.md。
如果要开发某个模块，再阅读对应 docs/modules/*.md。
当前迁移基线以归档文档和模块文档为准。
```

`docs/log.md` 如需保留，只建议作为不上下文、不进 Git 的私有冷备。遇到“当时为什么这么决定”的罕见问题时，再用 `rg` 定点搜索关键词，不要整篇打开或交给模型全量消化。

启动方式按 [本地开发指南](../development.md) 执行。建议新电脑先用 Docker 全量模式跑通，再切到 Mac 宿主机混合开发模式。

```text
第一步：Docker 全量运行
  目标：确认仓库、依赖、Compose、Mock 模型主链路可用

第二步：宿主机混合开发
  目标：进入日常热更新、断点调试和多终端开发
```

## 5. 当前关键工程决策

### 5.1 MySQL 是事实来源，Redis 不是

Run、消息、事件、记忆、Skill、MCP 配置和审计事实都以 MySQL 为准。Redis 用于 Celery broker、实时 Delta Stream 和取消加速信号；Redis 丢失时，客户端应通过 MySQL Snapshot 恢复。

```text
[MySQL] 事实：消息、Run、事件、配置、记忆
[Redis] 加速：任务、Delta、取消信号
```

### 5.2 单 Agent 基线先稳定，后续再做多 Agent

当前固定 `agent_key=general` 和 `runtime_version=0.1.0`，这是有意保留的基线。后续多 Agent 应在此基础上新增 Agent 配置、版本和绑定，不应推翻现有 Run / Event / Runtime 边界。

### 5.3 上下文压缩不删除完整历史，历史检索只派生索引

长期记忆和短期摘要只影响发给模型的 runtime messages，不删除 `messages` 表中的完整历史。历史原文精确检索 v1 已从 `messages` 和工具完成事件派生 `history_search_index`，用于补回摘要压缩后容易丢失的数字、代码、配置、报错和决策细节。

这条链路仍以 MySQL 为事实来源：索引可以重建，原文仍以 `messages` 为准。后续 RAG 不应重复解决聊天历史原文问题，而应专注知识库文档、企业资料、外部证据和引用来源。

### 5.4 MCP 先通用接入，再补治理工作台

当前已支持 `stdio` 和 `streamable_http`，并实现凭据托管、SSRF 防护、连接池、工具缓存和熔断。后续重点不是再重写协议层，而是补凭据轮换、allowlist 工作台、健康探测和审批闭环。

### 5.5 Skill 先保证三类闭环，再做平台化治理

当前 `system / org / user` 三类 Skill 已能运行和简化管理。后续扩展应优先增加发布审批、版本 diff、回滚、灰度和按 Agent 绑定，不要先引入复杂市场能力。

### 5.6 Provider 使用 LangChain 适配，但运行时语义由平台控制

Anthropic 兼容 Provider 使用 LangChain 适配真实网关差异；取消、重试、DLP、审计、草稿覆盖和 Snapshot 恢复仍由平台 Runtime 控制，不能把这些语义下沉给模型 SDK。

### 5.7 复杂审批是预留事件，不是已完成产品

当前已有 `approval.required` 事件用于表达阻断，但没有审批 API、审批工作台和审批后恢复 Run 的闭环。后续实现时需要把审批状态、Run 暂停 / 恢复、超时和结果未知一起设计。

### 5.8 Playwright 暂缓，不作为当前默认验收

当前本机环境下 Playwright 成本较高，已决定暂缓。默认验证先依赖 Python / TypeScript 单元测试、契约测试、类型检查和 Compose 配置检查。

## 6. 下一阶段推荐入口

优先级建议：

```text
1. 多 Agent 管理
   |
   +--Agent 表 / 配置 / 版本
   +--Agent 与 Skill / MCP / Provider / Memory 策略绑定
   +--Web 选择与管理入口

2. RAG / 知识库检索
   |
   +--文档上传 / 切片 / 索引
   +--引用来源和权限隔离

3. 人工审批闭环
   |
   +--approval API
   +--审批工作台
   +--Run 暂停 / 恢复 / 超时 / 拒绝

4. 企业身份与生产治理
   |
   +--SSO / MFA / RBAC
   +--版本化迁移
   +--备份恢复 / 监控告警 / 审计检索
```

选择下一阶段时，不要同时铺太多模块。每一阶段仍沿用“详细设计文档与代码同步交付”的规则。

## 7. 新模块开发规则

新增功能时继续遵守：

- 中文说明、中文注释、中文文档。
- 协议字段、类名、函数名、数据库字段、错误码和事件名使用英文。
- 复杂流程使用纯文本字符图，不依赖 Mermaid。
- 修改功能、接口、状态机或数据模型时，同一轮必须同步更新 Markdown。
- 安全、事务、锁、幂等、租约、DLP、SSE 游标、恢复逻辑必须写中文注释说明“为什么”。
- 不提交真实密钥、密码、Cookie、Token、模型 Key 或数据库连接串。

复杂模块文档仍按统一结构：

```text
1. 模块目标与不负责的范围
2. 主要组件及依赖关系
3. API 或内部接口
4. 数据模型和状态机
5. 正常流程字符图
6. 失败、取消和恢复流程字符图
7. 权限、安全、并发和幂等规则
8. 配置项
9. 测试场景
10. 当前限制和后续扩展点
```

## 8. 迁移后冒烟验证

新电脑不迁移数据库时，第一次启动会是空库。建议先用 Mock 模式确认主链路：

```bash
cp .env.example .env
docker compose up --build -d
ADMIN_PASSWORD='请替换为至少12位强密码' docker compose run --rm -e ADMIN_PASSWORD bff pnpm cli:create-admin -- --username admin
```

访问：

```text
http://localhost:8080
```

最小冒烟清单：

```text
[登录] -> [新建会话] -> [发送消息] -> [看到流式回复]
      -> [刷新页面恢复] -> [停止生成] -> [退出登录]
```

历史原文精确检索冒烟：

```text
[较早一轮发送配置/报错/代码] -> [下一轮询问“之前/上次/原文”]
                          -> [页面出现历史原文命中调试卡片]
                          -> [模型回答可引用安全 snippet]
```

如果要继续本机热更新开发，再切到宿主机混合开发模式。

## 9. 推荐质量命令

不跑 Playwright 的默认验证：

```bash
uv run ruff check apps/agent-api/src apps/agent-api/tests apps/agent-worker/src apps/agent-worker/tests
uv run mypy
uv run pytest -m "not integration"
pnpm --filter @tagent/event-contracts test
pnpm --filter @tagent/web test
pnpm typecheck
docker compose config --quiet
```

如果本机浏览器环境稳定，再单独补 Playwright，不作为迁移后第一步。

## 10. 最近一次已知验证

以下结果来自上一轮开发周期的已知记录，适合作为迁移后复现的基线，不代表本次重新执行：

- `uv run ruff check apps/agent-api/src apps/agent-api/tests apps/agent-worker/src apps/agent-worker/tests`
- `uv run mypy`
- `uv run pytest -m "not integration"`：43 passed, 2 deselected
- `pnpm --filter @tagent/event-contracts test`
- `pnpm --filter @tagent/web test`
- `pnpm typecheck`
- `pnpm contracts:check`
- `docker compose config --quiet`

## 11. 继续开发前的检查清单

```text
[ ] git status 干净或已明确保留本地改动
[ ] .env 已按新电脑重建，不含提交风险
[ ] Docker / Node / pnpm / Python / uv 版本符合 docs/development.md
[ ] Mock 模式能完成一次聊天
[ ] 真实模型配置能完成一次聊天
[ ] 下一阶段已有对应模块设计文档
[ ] 新增功能同步更新 docs/modules 或 docs/archive
```

## 12. 相关归档

- [企业版 Agent 差距归档](enterprise-agent-gap.md)
- [历史原文精确检索模块](../modules/history-retrieval.md)
- [系统架构](../architecture.md)
- [本地开发指南](../development.md)
- [测试策略与验收](../testing.md)
- [运维手册](../operations.md)
