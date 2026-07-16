import { expect, test } from "@playwright/test";

test.skip(
  !process.env.E2E_PASSWORD,
  "设置 E2E_PASSWORD 后运行真实 Compose 端到端测试",
);

test("登录、新建会话、流式回复、刷新恢复、停止与退出", async ({ page }) => {
  const username = process.env.E2E_USERNAME ?? "admin";
  const password = process.env.E2E_PASSWORD;

  await page.goto("/");
  await page.getByLabel("用户名").fill(username);
  await page.getByLabel("密码").fill(password ?? "");
  await page.getByRole("button", { name: "登录" }).click();
  await expect(page.getByRole("button", { name: "新建会话" })).toBeVisible();

  await page.getByRole("button", { name: "新建会话" }).click();
  await page.getByPlaceholder("输入消息…").fill("端到端测试");
  await page.getByRole("button", { name: "发送" }).click();
  await expect(page.getByText(/Mock Agent|Mock 模型/)).toBeVisible();
  await page.reload();
  await expect(page.getByText("端到端测试")).toBeVisible();

  const stop = page.getByRole("button", { name: "停止生成" });
  if (await stop.isVisible()) await stop.click();
  await page.getByRole("button", { name: "退出" }).click();
  await expect(page.getByRole("button", { name: "登录" })).toBeVisible();
});
