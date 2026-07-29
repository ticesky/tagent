# Skill 运行时模块

## 1. 模块目标与不负责的范围

本模块让 Agent 在模型调用前加载和匹配 Skill，并把命中的 Skill 作为 system context 注入运行时。当前完整支持三类 Skill：`system` 系统内置、`org` 组织/管理员发布、`user` 用户私有。它负责存储模型、文件开发模式、匹配、覆盖优先级、事件、DLP 和上下文注入；不负责上传页面、管理员审核工作台、Skill 沙箱执行、Skill 评分和跨租户市场。

## 2. 主要组件及依赖关系

- `skill_packages`：MySQL Skill 包表，内容以 BLOB 保存，配套元数据、触发词、状态和哈希。
- `apps/agent-worker/src/tagent_agent_worker/skills.py`：加载 MySQL 与文件目录 Skill、执行匹配、构建上下文。
- `apps/agent-worker/src/tagent_agent_worker/tasks.py`：在工具循环与模型调用前注入 Skill，并发布 `skill.*` 事件。
- `packages/event-contracts`：`skill.matched` 与 `skill.failed` 契约。
- Web：只读展示 Skill 状态，不提供管理入口。

## 3. API 或内部接口

运行时接口：

```text
load_skills(session, root_dir, org_id, user_id, max_content_chars) -> list[SkillDefinition]
select_matching_skills(skills, content, max_matches) -> list[SkillMatch]
build_skill_context(matches) -> system_message | None
```

本地文件目录结构：

```text
skills/
  system/
    writer/SKILL.md
  org/
    default/
      writer/SKILL.md
  user/
    user-uuid/
      writer/SKILL.md
```

`SKILL.md` 可带简单 front matter：

```text
---
name: 写作助手
version: 1.0.0
trigger_keywords: 写作,文案,润色
always_on: false
---
这里写 Skill 指令正文。
```

显式触发：

```text
{{skill:writer}} 帮我润色下面这段话
```

## 4. 数据模型和状态机

`skill_packages` 字段：

```text
id
scope              system | org | user
org_id             组织 Skill 绑定
user_id            用户 Skill 绑定
skill_key
version
name
description
status             active | disabled
trigger_keywords   JSON数组
always_on
content_blob       Skill正文
content_sha256
created_by
created_at
updated_at
```

状态：

```text
[disabled] --启用--> [active]
     ^                 |
     |                 +--停用
     +-----------------+

[active] --命中--> [skill.matched]
        --DLP阻断--> [skill.failed]
```

## 5. 正常流程字符图

```text
[Run 开始]
    |
    +--读取 Thread org_id / Run user_id
    v
[加载 Skill]
    |
    +--MySQL: system/org/user active Skill
    +--文件: skills/system, skills/org/{org}, skills/user/{user}
    v
[去重覆盖]
    |
    +--同 skill_key: user > org > system
    v
[匹配]
    |
    +--显式 {{skill:key}}
    +--always_on
    +--trigger_keywords/name/description 命中
    v
[skill.matched]
    |
    v
[构造 system context]
    |
    v
[后续工具循环 / 模型调用]
```

## 6. 失败、取消和恢复流程字符图

```text
[加载 Skill]
    +--文件不可读 / 数据库异常----> [skill.failed: SKILL_LOAD_FAILED]
    |                                  |
    |                                  +--run.failed
    |
    +--Skill 内容命中 DLP----------> [skill.failed: SKILL_DLP_BLOCKED]
                                       |
                                       +--只记录 rule_id + content_hash
                                       +--run.failed

[Worker 崩溃]
    |
    +--租约过期后重投
    |
    +--重新加载 Skill 并重新匹配
```

Skill 注入发生在模型调用前；如果用户取消已经到达，后续工具和模型阶段会按 Run 取消逻辑终止。当前不承诺“锁定当时版本并续跑”，后续可在 Run Checkpoint 中记录 Skill 版本快照。

## 7. 权限、安全、并发和幂等规则

- `system` Skill 对所有用户可见；`org` 只对同组织可见；`user` 只对拥有者可见。
- 同名 Skill 覆盖顺序为 `user > org > system`，允许个人定制覆盖组织默认，组织默认覆盖系统模板。
- MySQL Skill 内容以 BLOB 存储并保存 SHA-256，便于版本完整性校验和后续附件包扩展。
- 文件 Skill 只用于本地开发和系统内置，不作为生产上传管理的唯一事实来源。
- Skill 内容出站到模型前必须做 DLP；命中不记录原文。
- 事件 payload 只包含 key、scope、版本、原因、哈希和错误码，不包含 Skill 正文。
- 每次 Run 最多注入 `SKILL_MAX_MATCHES` 个 Skill，每个 Skill 最多读取 `SKILL_MAX_CONTENT_CHARS` 字符，避免上下文爆炸。

## 8. 配置项

| 配置 | 默认值 | 说明 |
| --- | --- | --- |
| `SKILL_ENABLED` | `true` | 是否启用 Skill 匹配与注入 |
| `SKILL_ROOT_DIR` | `skills` | 本地文件 Skill 根目录 |
| `SKILL_MAX_MATCHES` | `5` | 单次 Run 最大命中数量 |
| `SKILL_MAX_CONTENT_CHARS` | `8000` | 单个 Skill 最大正文字符数 |

## 9. 测试场景

- system/org/user 三类目录均可加载。
- 同名 Skill 按 `user > org > system` 覆盖。
- 显式触发优先于 always_on 和关键词匹配。
- Skill 内容命中 DLP 时只记录规则和哈希。
- MySQL Skill 和文件 Skill 同时存在时，MySQL 版本优先。
- 超过匹配数量和内容长度时按配置截断。

## 10. 当前限制和后续扩展点

当前只实现运行时加载和只读事件展示，管理端上传、校验、启停和回滚 API 留到下一轮。后续会补 Skill 包校验、管理员/用户管理页面、版本锁定、审批发布、向量化自动匹配和按 Agent 绑定 Skill。
