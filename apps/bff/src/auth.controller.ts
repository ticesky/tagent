import {
  Body,
  Controller,
  Get,
  Inject,
  Post,
  Req,
  Res,
  ForbiddenException,
} from "@nestjs/common";
import type { FastifyReply, FastifyRequest } from "fastify";
import { AuthService } from "./auth.service.js";
import type { AppConfig } from "./config.js";
import { randomToken } from "./security.js";
import { CONFIG } from "./tokens.js";

@Controller("api/v1/auth")
export class AuthController {
  constructor(
    @Inject(AuthService)
    private readonly auth: AuthService,
    @Inject(CONFIG) private readonly config: AppConfig,
  ) {}
  @Get("csrf") async csrf(
    @Req() request: FastifyRequest,
    @Res() reply: FastifyReply,
  ) {
    let token = randomToken();
    if (request.cookies.tagent_session) {
      try {
        const { session } = await this.auth.authenticate(
          request.cookies.tagent_session,
        );
        token = await this.auth.rotateCsrf(session);
      } catch {
        // 过期 Cookie 不泄漏会话存在性；仍签发仅可用于登录的双提交种子。
      }
    }
    reply.setCookie("tagent_csrf_seed", token, {
      httpOnly: false,
      sameSite: "lax",
      secure: this.config.cookieSecure,
      path: "/",
    });
    return reply.send({ csrf_token: token });
  }
  @Post("login") async login(
    @Body() body: { username?: string; password?: string },
    @Req() request: FastifyRequest,
    @Res() reply: FastifyReply,
  ) {
    this.assertOrigin(request);
    const loginCsrf = request.headers["x-csrf-token"];
    if (!loginCsrf || loginCsrf !== request.cookies.tagent_csrf_seed) {
      throw new ForbiddenException("CSRF校验失败");
    }
    const result = await this.auth.login(
      body.username ?? "",
      body.password ?? "",
    );
    reply.setCookie("tagent_session", result.session, {
      httpOnly: true,
      sameSite: "lax",
      secure: this.config.cookieSecure,
      path: "/",
      maxAge: 604800,
    });
    return reply.send({ user: result.user, csrf_token: result.csrf });
  }
  @Get("me") async me(@Req() request: FastifyRequest) {
    return (await this.auth.authenticate(request.cookies.tagent_session)).user;
  }
  @Post("logout") async logout(
    @Req() request: FastifyRequest,
    @Res() reply: FastifyReply,
  ) {
    this.assertOrigin(request);
    const { session } = await this.auth.authenticate(
      request.cookies.tagent_session,
    );
    if (
      !this.auth.verifyCsrf(
        session,
        request.headers["x-csrf-token"] as string | undefined,
      )
    ) {
      throw new ForbiddenException("CSRF校验失败");
    }
    await this.auth.revoke(request.cookies.tagent_session);
    reply.clearCookie("tagent_session", { path: "/" });
    return reply.send({ ok: true });
  }
  private assertOrigin(request: FastifyRequest): void {
    if (
      !request.headers.origin ||
      !this.config.allowedOrigins.has(request.headers.origin)
    )
      throw new ForbiddenException("来源校验失败");
  }
}
