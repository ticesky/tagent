import "reflect-metadata";
import { AuthService } from "./auth.service.js";
import { loadConfig } from "./config.js";
import { createPool, ensureSchema } from "./database.js";

const args = process.argv.slice(2);
const value = (name: string): string | undefined => {
  const index = args.indexOf(name);
  return index >= 0 ? args[index + 1] : undefined;
};
const username = value("--username") ?? process.env.ADMIN_USERNAME ?? "admin";
const password = value("--password") ?? process.env.ADMIN_PASSWORD;
if (!password || password.length < 12) {
  throw new Error(
    "请通过 --password 或 ADMIN_PASSWORD 提供至少12位密码；生产环境应通过Secret注入",
  );
}
const config = loadConfig();
const pool = createPool(config);
await ensureSchema(pool);
const service = new AuthService(pool, config);
const id = await service.createUser(username, password, "admin");
console.log(`管理员已创建：${username} (${id})`);
await pool.end();
