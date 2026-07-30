# Skill 简化管理模块

## 1. 模块目标与不负责的范围

本模块提供 Skill 的基础管理闭环：列表、创建、编辑、校验、启停和删除。它复用 `skill_packages` 表和运行时加载逻辑，不做审批流、市场、评分、复杂版本回滚和富文本编辑器。

## 2. 主要组件及依赖关系

- `skill_packages`：保存 system/org/user 三类 Skill。
- FastAPI `/api/v1/skills`：提供管理接口。
- Web Skill 管理页：textarea 编辑 `SKILL.md` 内容。
- Worker Skill Runtime：继续按 `user > org > system` 覆盖。

## 3. API 或内部接口

```text
GET    /api/v1/skills
POST   /api/v1/skills
GET    /api/v1/skills/{skill_id}
PATCH  /api/v1/skills/{skill_id}
DELETE /api/v1/skills/{skill_id}
POST   /api/v1/skills/{skill_id}/validate
POST   /api/v1/skills/{skill_id}/enable
POST   /api/v1/skills/{skill_id}/disable
```

## 4. 数据模型和状态机

```text
[disabled] --enable--> [active]
     ^                   |
     |                   +--disable
     |
     +--delete---------- [deleted]
```

## 5. 正常流程字符图

```text
[用户/管理员填写Skill]
       |
       +--权限校验
       +--DLP校验
       +--大小/触发词校验
       v
[skill_packages]
       |
       v
[Worker下一次Run加载]
       |
       +--user > org > system 覆盖
       v
[skill.matched]
```

## 6. 失败、取消和恢复流程字符图

```text
[创建/编辑]
   +--权限不足------> [403]
   +--DLP命中-------> [400 SKILL_INVALID]
   +--重复版本------> [409]

[Run执行中]
   +--Skill被停用----> [当前Run不回滚，下一Run生效]
```

## 7. 权限、安全、并发和幂等规则

- admin 可管理 `system` 和 `org` Skill。
- 普通用户只可管理自己的 `user` Skill。
- 删除是软删除，运行时只加载 `active`。
- Skill 内容入库和注入前都做 DLP。
- 同一 scope/owner/key/version 不能重复。

## 8. 配置项

| 配置 | 默认值 | 说明 |
| --- | --- | --- |
| `SKILL_ENABLED` | `true` | 是否启用运行时匹配 |
| `SKILL_MAX_MATCHES` | `5` | 单次 Run 最大命中 |
| `SKILL_MAX_CONTENT_CHARS` | `8000` | 单 Skill 注入上限 |

## 9. 测试场景

- 普通用户不能创建 org/system Skill。
- admin 可创建 org Skill。
- DLP 命中时创建失败。
- enable/disable 后运行时只加载 active。
- 同名覆盖优先级仍为 `user > org > system`。

## 10. 当前限制和后续扩展点

当前是简化管理页，不做审批、评分、市场和版本回滚。后续可增加发布审批、版本 diff、灰度启用和按 Agent 绑定。
