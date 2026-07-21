import {
  All,
  BadGatewayException,
  Controller,
  DynamicModule,
  ForbiddenException,
  Get,
  Inject,
  Module,
  Req,
  Res,
  UnauthorizedException,
} from "@nestjs/common";
import type { FastifyReply, FastifyRequest } from "fastify";
import type { Pool } from "mysql2/promise";
import { Readable } from "node:stream";
import { AuthController } from "./auth.controller.js";
import { AuthService } from "./auth.service.js";
import type { AppConfig } from "./config.js";
import { internalToken } from "./security.js";
import { CONFIG, POOL } from "./tokens.js";

@Controller()
class ProxyController {
  constructor(
    @Inject(AuthService)
    private readonly auth: AuthService,
    @Inject(CONFIG) private readonly config: AppConfig,
  ) {}

  @Get("health") health(): { status: string } {
    return { status: "ok" };
  }

  @All("api/v1/*")
  async proxy(
    @Req() request: FastifyRequest,
    @Res() reply: FastifyReply,
  ): Promise<void> {
    const path = request.url;
    if (path.startsWith("/api/v1/auth/")) throw new UnauthorizedException();
    const { user, session } = await this.auth.authenticate(
      request.cookies.tagent_session,
    );
    if (!["GET", "HEAD"].includes(request.method)) {
      const origin = request.headers.origin;
      if (!origin || !this.config.allowedOrigins.has(origin))
        throw new ForbiddenException("来源校验失败");
      if (
        !this.auth.verifyCsrf(
          session,
          request.headers["x-csrf-token"] as string | undefined,
        )
      )
        throw new ForbiddenException("CSRF校验失败");
    }
    const token = await internalToken(this.config, user);
    const abort = new AbortController();
    request.raw.once("close", () => abort.abort());
    let upstream: Response;
    try {
      upstream = await fetch(`${this.config.agentApiUrl}${path}`, {
        method: request.method,
        signal: abort.signal,
        headers: {
          authorization: `Bearer ${token}`,
          "content-type": request.headers["content-type"] ?? "application/json",
          ...(request.headers["idempotency-key"]
            ? { "idempotency-key": String(request.headers["idempotency-key"]) }
            : {}),
          ...(request.headers["last-event-id"]
            ? { "last-event-id": String(request.headers["last-event-id"]) }
            : {}),
        },
        body: ["GET", "HEAD"].includes(request.method)
          ? undefined
          : JSON.stringify(request.body ?? {}),
      });
    } catch {
      throw new BadGatewayException("Agent 服务暂时不可用");
    }
    reply.code(upstream.status);
    reply.header(
      "content-type",
      upstream.headers.get("content-type") ?? "application/json",
    );
    if (
      upstream.body &&
      upstream.headers.get("content-type")?.includes("text/event-stream")
    ) {
      reply.header("cache-control", "no-cache, no-transform");
      reply.header("x-accel-buffering", "no");
      reply.header("connection", "keep-alive");
      return void reply.send(Readable.from(upstream.body));
    }
    reply.send(await upstream.text());
  }
}

@Module({})
export class AppModule {
  static register(pool: Pool, config: AppConfig): DynamicModule {
    return {
      module: AppModule,
      controllers: [AuthController, ProxyController],
      providers: [
        AuthService,
        { provide: POOL, useValue: pool },
        { provide: CONFIG, useValue: config },
      ],
    };
  }
}
