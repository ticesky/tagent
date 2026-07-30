# 记忆与上下文压缩模块

## 1. 模块目标与不负责的范围

本模块负责把完整历史消息转换为可控模型上下文：长期记忆、会话短期摘要、最近原文消息和当前输入。压缩只影响发给模型的内容，不删除 `messages` 表中的完整历史。本模块不负责 RAG、知识库文档检索、向量索引、历史原文精确检索和跨用户共享记忆；历史原文找回单独见 [历史原文精确检索](history-retrieval.md)。

## 2. 主要组件及依赖关系

- `thread_summaries`：保存每个会话的短期摘要和覆盖到的消息序号。
- `user_memories`：保存用户长期记忆，用户可查看、编辑和删除。
- `memory_audit_events`：记录自动抽取、用户修改和 DLP 阻断。
- Worker `memory_context`：在模型调用前拼接记忆、摘要和最近消息。
- Web “我的记忆”：提供简单管理入口。

## 3. API 或内部接口

```text
GET    /api/v1/memories
POST   /api/v1/memories
PATCH  /api/v1/memories/{memory_id}
DELETE /api/v1/memories/{memory_id}

build_memory_context_messages(...)
refresh_thread_summary(...)
extract_and_store_long_memories(...)
```

## 4. 数据模型和状态机

```text
user_memories.status:

[active] --用户停用--> [disabled]
   |
   +--用户删除-------> [deleted]

thread_summaries:

[不存在] --达到压缩阈值--> [已生成]
                       |
                       +--后续成功Run覆盖更新
```

## 5. 正常流程字符图

```text
[Run running]
     |
     +--读取完整历史消息
     +--读取 active 长期记忆
     +--读取 thread_summary
     v
[上下文预算判断]
     |
     +--未超限 --> [长期记忆 + 完整历史]
     |
     +--超限 ----> [长期记忆 + 会话摘要 + 最近N条原文 + 当前输入]
     v
[Skill / Tool / MCP / Model]
     |
     v
[Run succeeded]
     |
     +--刷新 thread_summary
     +--抽取长期记忆候选
     +--DLP / 去重 / 写入 user_memories
```

## 6. 失败、取消和恢复流程字符图

```text
[记忆注入]
     +--命中DLP----------> [run.failed: MEMORY_DLP_BLOCKED]

[Run failed/cancelled]
     +--不抽取长期记忆
     +--不刷新摘要

[Worker重试]
     +--重新读取完整历史
     +--摘要覆盖写入，不追加拼接
```

## 7. 权限、安全、并发和幂等规则

- 用户只能访问自己的长期记忆。
- 删除采用软删除，`deleted` 记忆不再注入上下文。
- 长期记忆写入前做 DLP，命中只记录规则和哈希。
- 自动抽取按内容哈希去重，Worker 重试不会写入重复记忆。
- 当前输入和最近消息优先级最高，压缩不能替代当前输入。
- 完整历史消息仍保存在 MySQL，可由后续历史检索或 RAG 精确找回。

## 8. 配置项

| 配置 | 默认值 | 说明 |
| --- | --- | --- |
| `MEMORY_ENABLED` | `true` | 是否启用记忆上下文 |
| `LONG_MEMORY_ENABLED` | `true` | 是否启用长期记忆 |
| `MEMORY_MAX_ITEMS` | `20` | 单次注入长期记忆上限 |
| `CONTEXT_MAX_TOKENS` | `12000` | 模型上下文预算 |
| `CONTEXT_RECENT_MESSAGES` | `12` | 最近原文消息数量 |
| `SUMMARY_TRIGGER_TOKENS` | `6000` | 触发摘要阈值 |
| `SUMMARY_TARGET_TOKENS` | `1200` | 摘要目标大小 |

## 9. 测试场景

- 用户新增、编辑、删除长期记忆。
- 长期记忆 DLP 阻断。
- 上下文超限时保留摘要、最近消息和当前输入。
- 摘要覆盖更新不重复拼接。
- 自动抽取长期记忆按哈希去重。

## 10. 当前限制和后续扩展点

当前摘要采用保守抽取式摘要，长期记忆抽取优先请求模型并带启发式兜底。历史原文精确检索已经单独实现，用来补回摘要压缩后丢失的数字、代码片段和原文细节；后续 RAG 仍只负责知识库文档检索，不与聊天历史索引混用。
