import "reflect-metadata";
import cookie from "@fastify/cookie";
import { NestFactory } from "@nestjs/core";
import {
  FastifyAdapter,
  type NestFastifyApplication,
} from "@nestjs/platform-fastify";
import { AppModule } from "./app.module.js";
import { loadConfig } from "./config.js";
import { createPool, ensureSchema } from "./database.js";

async function bootstrap(): Promise<void> {
  const config = loadConfig();
  const pool = createPool(config);
  await ensureSchema(pool);
  const app = await NestFactory.create<NestFastifyApplication>(
    AppModule.register(pool, config),
    new FastifyAdapter({ logger: true, bodyLimit: 1_000_000 }),
  );
  await app.register(cookie);
  app.enableShutdownHooks();
  await app.listen(config.port, "0.0.0.0");
}

await bootstrap();
