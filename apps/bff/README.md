# BFF

NestJS/Fastify BFF 是浏览器的唯一后端入口，负责本地认证、Session、CSRF、登录锁定、内部JWT和Agent API/SSE代理。浏览器不可直连Python服务。

开发启动：`pnpm --filter @tagent/bff dev`。初始化管理员：`ADMIN_PASSWORD='安全密码' pnpm --filter @tagent/bff cli:create-admin -- --username admin`。详细说明见 [认证模块](../../docs/modules/authentication.md)。
