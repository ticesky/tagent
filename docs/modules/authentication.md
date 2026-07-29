# 本地认证模块

## 1. 模块目标与不负责的范围

本模块由 BFF 独占认证数据与浏览器认证接口，负责本地用户名密码登录、会话、CSRF、防暴力破解、审计和发给 Python 服务的短期内部 JWT。它不负责企业 SSO、用户管理页面、密码找回、MFA 或外部身份提供商接入；首个管理员及后续用户通过容器内 CLI 管理。

## 2. 主要组件及依赖关系

- `AuthController`：暴露浏览器认证接口。
- `AuthService`：密码校验、失败计数、锁定和会话生命周期。
- `SessionGuard`：校验不透明 Cookie，并更新空闲时间。
- `CsrfGuard`：校验 CSRF Token 与 `Origin`。
- `InternalJwtService`：签发 60 秒内部 JWT，Python 仍须做资源所有权校验。
- MySQL：保存 `users`、`sessions`、`auth_audit_events`。

浏览器不能直接访问 Python 服务；BFF 是唯一公开认证边界。

## 3. API 或内部接口

| 接口 | 认证 | 说明 |
| --- | --- | --- |
| `GET /api/v1/auth/csrf` | 否 | 创建或轮换匿名 CSRF 上下文并返回 Token |
| `POST /api/v1/auth/login` | 否 | 校验 Origin、CSRF、用户名与密码 |
| `POST /api/v1/auth/logout` | 是 | 吊销当前 Session 并清除 Cookie |
| `GET /api/v1/auth/me` | 是 | 返回 `id`、`username`、`role` |

改变状态的浏览器请求必须携带 `X-CSRF-Token`。认证 Cookie 使用 `HttpOnly`、`SameSite=Lax`，生产环境必须开启 `Secure`。内部 JWT 至少包含 `sub`、`username`、`role`、`iat`、`exp`、`jti`，`aud` 固定为 `agent-api`。

## 4. 数据模型和状态机

`users` 保存规范化用户名、Argon2id 哈希、角色、失败次数和锁定时间；`sessions` 只保存随机 Session Token 的 SHA-256 哈希、CSRF 哈希、最后活动时间、绝对过期时间和吊销时间；`auth_audit_events` 保存结果、原因、用户、来源 IP 哈希与时间，不保存密码、Cookie 或 Token。

```text
[可登录]
   | 连续失败 1..4 次
   v
[可登录且计数增加] --成功--> [计数清零]
   | 第 5 次失败
   v
[锁定 15 分钟] --到期--> [可登录]

[Session 有效] --空闲超过 12 小时--> [过期]
       |
       +--创建超过 7 天-----------> [过期]
       +--主动退出/管理员吊销-----> [已吊销]
```

## 5. 正常流程字符图

```text
[浏览器] --获取 CSRF--> [BFF]
    |
    | 用户名/密码 + CSRF + Origin
    v
[BFF] ----Argon2id 校验----> [MySQL users]
    | 成功
    +----生成随机 Session----> [MySQL sessions]
    |
    +----Set-Cookie----------> [浏览器]
    |
    +----60 秒内部 JWT-------> [Agent API]
                                  |
                                  +--按 sub 再验资源所有权
```

浏览器刷新后如果 Session 仍有效，前端会先调用 `GET /api/v1/auth/me` 恢复用户身份，再轮换一次匿名 CSRF 种子，确保后续新建会话、发送、停止和退出都继续满足双提交要求。

## 6. 失败、取消和恢复流程字符图

```text
[登录请求]
    |
    +--CSRF/Origin 失败------> [403 CSRF_INVALID / ORIGIN_DENIED]
    +--凭据失败--------------> [统一 401 AUTH_INVALID]
    |                              |
    |                              +--事务内增加失败次数
    |                              +--达到 5 次写入 locked_until
    +--账户锁定--------------> [429 AUTH_LOCKED]

[已登录请求] --Cookie 丢失/过期--> [401 SESSION_EXPIRED]
       |                              |
       |                              +--前端清理内存状态并返回登录页
       +--内部 JWT 过期-----------> [BFF 重新签发后重试一次]
```

认证流程没有业务取消状态。数据库失败时不得把已生成但未持久化的 Session Cookie 返回浏览器。

## 7. 权限、安全、并发和幂等规则

- 密码使用 Argon2id；参数以线上基准测试结果配置，禁止降级为快速哈希。
- 用户名比较和失败响应保持一致，避免枚举账户；锁定判断与失败计数必须在行锁事务内完成。
- 登录成功后轮换匿名 CSRF 上下文；退出接口重复调用视为成功。
- Session Token、CSRF Token、内部 JWT、密码和模型密钥禁止写日志。
- `Origin` 必须精确匹配允许列表，不接受后缀或子串匹配。无 `Origin` 的非浏览器健康检查只能访问只读公开端点。
- BFF 和 Agent API 共享的 JWT 密钥必须至少 32 字节，生产环境从密钥系统注入。
- `admin` 与 `user` 本轮均可聊天；只有 `admin` 可使用用户初始化 CLI。CLI 的首次初始化允许空库执行，后续创建需显式管理员授权。

## 8. 配置项

| 配置 | 默认值 | 说明 |
| --- | --- | --- |
| `SESSION_SECRET` | 无 | Session 派生密钥，至少 32 字节 |
| `INTERNAL_JWT_SECRET` | 无 | 内部 JWT 签名密钥，至少 32 字节 |
| `COOKIE_SECURE` | `false` | HTTPS 环境必须为 `true` |
| `ALLOWED_ORIGINS` | `http://localhost:8080,http://127.0.0.1:8080,http://[::1]:8080` | 逗号分隔的精确 Origin；本地开发同时允许 localhost、IPv4 和 IPv6 回环地址 |
| `SESSION_IDLE_HOURS` | `12` | 空闲有效期 |
| `SESSION_ABSOLUTE_DAYS` | `7` | 绝对有效期 |
| `AUTH_LOCK_ATTEMPTS` | `5` | 锁定阈值 |
| `AUTH_LOCK_MINUTES` | `15` | 锁定时长 |

## 9. 测试场景

- 正确登录、退出、`me` 和 Session 活动时间刷新。
- 已登录刷新后重新获取 CSRF，并继续通过后续状态修改请求。
- 密码错误 5 次后锁定，15 分钟后恢复，成功登录清零计数。
- 空闲和绝对过期边界，吊销后 Cookie 不能复用。
- 缺失、错误和跨 Session CSRF Token；伪造、缺失和端口不同的 Origin。
- Session 固定攻击、并发失败计数、用户枚举响应一致性。
- 内部 JWT 的受众、签名、过期时间和篡改校验。
- 审计及应用日志不出现密码、Cookie、CSRF Token 或 JWT。

## 10. 当前限制和后续扩展点

本轮仅支持本地账号和 CLI 管理，未提供密码策略管理、MFA、SSO、密钥轮换协议和 Session 管理页面。后续可在不改变浏览器 Session 边界的前提下增加 OIDC，并通过 `auth_audit_events` 扩展统一审计。
