import {
  test,
  expect,
  type Page,
  type APIRequestContext,
} from "@playwright/test";
import { mkdir } from "node:fs/promises";

const password = process.env.LINKFLOW_E2E_PASSWORD || "Local-test-2026!";
let sequence = 0;
const unique = () => `e2e-${Date.now()}-${++sequence}`;
async function login(page: Page) {
  await page.goto("/");
  await page.getByLabel("管理员账号").fill("admin");
  await page.getByLabel("密码", { exact: true }).fill(password);
  await page.getByRole("button", { name: "登录工作台" }).click();
  await expect(
    page.getByRole("heading", { name: "让每一次连接，都有方向。" }),
  ).toBeVisible();
}
async function nav(page: Page, name: string) {
  if (await page.getByRole("button", { name: "展开菜单" }).isVisible())
    await page.getByRole("button", { name: "展开菜单" }).click();
  await page.locator("nav").getByRole("button", { name, exact: true }).click();
}
async function createLink(
  page: Page,
  title: string,
  url: string,
  code: string,
) {
  await page
    .getByRole("button", { name: "创建链接", exact: true })
    .first()
    .click();
  await page.getByLabel("链接名称", { exact: true }).fill(title);
  await page.getByLabel("目标网址", { exact: true }).fill(url);
  await page.getByPlaceholder("product-guide").fill(code);
  await page
    .getByRole("dialog")
    .getByRole("button", { name: "创建链接", exact: true })
    .click();
  await expect(page.getByRole("dialog")).not.toBeVisible();
}
async function csrf(page: Page) {
  return (await page.context().cookies()).find((c) => c.name === "lf_csrf")!
    .value;
}
async function fixtureLink(page: Page, title: string, url: string) {
  const response = await page.request.post("/api/v1/links", {
    headers: { "x-csrf-token": await csrf(page) },
    data: { title, target_url: url },
  });
  expect(response.status()).toBe(201);
  return response.json();
}

test("数据库不可用时页面显示请求编号", async ({ page }) => {
  const requestId = "a123456789abcdef0123456789abcdef";
  await page.route("**/api/v1/auth/me", (route) =>
    route.fulfill({
      status: 503,
      headers: { "X-Request-ID": requestId },
      json: { detail: "数据库暂时不可用，请稍后重试" },
    }),
  );
  await page.goto("/");
  await expect(page.locator(".toast-message.error")).toContainText(requestId);
});

test("登录、概览和手机布局", async ({ page }, testInfo) => {
  const errors: string[] = [];
  page.on("pageerror", (error) => errors.push(error.message));
  await login(page);
  await expect(page.getByText("独立访客 · 估算")).toBeVisible();
  await expect(page.locator(".chart-wrapper svg")).toBeVisible();
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= innerWidth,
    ),
  ).toBe(true);
  await mkdir("../docs/screenshots", { recursive: true });
  await page.screenshot({
    path: `../docs/screenshots/${testInfo.project.name}-overview.png`,
    fullPage: true,
  });
  expect(errors).toEqual([]);
});

test("创建链接、改址、查看详情和关联二维码", async ({ page }) => {
  await login(page);
  await nav(page, "活链接");
  const title = unique(),
    code = unique();
  await createLink(page, title, "https://example.com/first", code);
  const entry = page
    .getByRole("row")
    .filter({ has: page.getByRole("button", { name: title, exact: true }) });
  await expect(entry).toBeVisible();
  let response = await page.request.get("/s/" + code, { maxRedirects: 0 });
  expect(response.status()).toBe(302);
  await entry
    .getByRole("button", { name: `编辑 ${title}`, exact: true })
    .click();
  await page
    .getByLabel("目标网址", { exact: true })
    .fill("https://example.org/changed");
  await page.getByRole("button", { name: "保存修改", exact: true }).click();
  await expect(page.getByRole("dialog")).not.toBeVisible();
  response = await page.request.get("/s/" + code, { maxRedirects: 0 });
  expect(response.headers()["location"]).toBe("https://example.org/changed");
  await page.getByRole("button", { name: title, exact: true }).click();
  await expect(
    page.getByRole("heading", { name: "关联动态二维码" }),
  ).toBeVisible();
  await page.locator(".bound-list button").first().click();
  await expect(
    page.getByRole("heading", { name: "二维码预览", exact: true }),
  ).toBeVisible();
  await expect(page.locator(".large-qr img")).toBeVisible();
});

test("动态二维码换绑与下载、统计", async ({ page }) => {
  await login(page);
  const name = unique(),
    target = unique();
  const a = await fixtureLink(page, name, "https://example.com/A");
  const b = await fixtureLink(page, target, "https://example.org/B");
  const qr = await (
    await page.request.get(`/api/v1/qrcodes/${a.default_qr_id}`)
  ).json();
  await nav(page, "二维码");
  await page.getByRole("textbox", { name: "搜索二维码" }).fill(name);
  const card = page
    .locator(".qr-card")
    .filter({ has: page.getByRole("heading", { name, exact: true }) });
  await expect(card).toBeVisible();
  await card.getByRole("button", { name: "换绑", exact: true }).click();
  await page.getByLabel("新绑定链接").selectOption(String(b.id));
  await page.getByRole("button", { name: "确认换绑" }).click();
  await expect(page.getByText(`当前绑定：${target} · 正常`)).toBeVisible();
  const redirected = await page.request.get("/q/" + qr.code, {
    maxRedirects: 0,
  });
  expect(redirected.headers()["location"]).toBe("https://example.org/B");
  for (const format of ["PNG", "SVG"]) {
    const download = page.waitForEvent("download");
    await page
      .getByRole("button", { name: `下载 ${format}`, exact: true })
      .click();
    expect((await download).suggestedFilename()).toMatch(
      new RegExp(`\\.${format.toLowerCase()}$`),
    );
  }
  await page
    .getByRole("dialog")
    .getByRole("button", { name: "访问统计", exact: true })
    .click();
  await expect(page.locator(".scope-pill")).toContainText(name);
  await expect(
    page.locator(".metrics .metric").first().locator("strong"),
  ).toHaveText("1");
});

test("静态中文二维码、外观编辑和固定内容", async ({ page }, testInfo) => {
  await login(page);
  await nav(page, "二维码");
  await page
    .getByRole("button", { name: "创建二维码", exact: true })
    .first()
    .click();
  await page.getByRole("button", { name: "静态二维码", exact: true }).click();
  const title = unique();
  await page.getByLabel("二维码名称").fill(title);
  await page.getByLabel("内容类型").selectOption("text");
  await page
    .getByLabel("固定内容", { exact: true })
    .fill("你好，LinkFlow！\n固定文本内容。");
  await page.getByRole("button", { name: "保存二维码" }).click();
  await expect(page.locator(".static-content")).toContainText("固定文本内容。");
  await page.getByRole("button", { name: "编辑外观", exact: true }).click();
  await expect(page.getByLabel("固定内容", { exact: true })).toHaveCount(0);
  await page.getByLabel("二维码名称").fill(title + "-外观");
  await page.getByRole("button", { name: "保存二维码" }).click();
  await expect(page.locator(".static-content")).toContainText("固定文本内容。");
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= innerWidth,
    ),
  ).toBe(true);
  await page.getByRole("button", { name: "关闭弹窗", exact: true }).click();
  await page.screenshot({
    path: `../docs/screenshots/${testInfo.project.name}-qrcodes.png`,
    fullPage: testInfo.project.name === "desktop",
  });
});

test("批量启停、删除提示与退出", async ({ page }) => {
  await login(page);
  const name = unique(),
    link = await fixtureLink(page, name, "https://example.org/batch");
  await nav(page, "活链接");
  await page.getByRole("textbox", { name: "搜索链接" }).fill(name);
  await page
    .getByRole("checkbox", { name: `选择 ${name}`, exact: true })
    .check();
  await page
    .locator(".batch-bar")
    .getByRole("button", { name: "停用", exact: true })
    .click();
  await expect(page.locator(".status.disabled")).toContainText("已停用");
  expect(
    (await page.request.get("/s/" + link.code, { maxRedirects: 0 })).status(),
  ).toBe(410);
  await page
    .getByRole("checkbox", { name: `选择 ${name}`, exact: true })
    .check();
  await page
    .locator(".batch-bar")
    .getByRole("button", { name: "启用", exact: true })
    .click();
  await expect(page.locator(".status.active")).toContainText("正常");
  await page
    .getByRole("checkbox", { name: `选择 ${name}`, exact: true })
    .check();
  let dialogs = 0;
  page.on("dialog", async (dialog) => {
    dialogs++;
    await dialog.accept();
  });
  await page
    .locator(".batch-bar")
    .getByRole("button", { name: "删除", exact: true })
    .click();
  await expect(page.getByRole("button", { name, exact: true })).toHaveCount(0);
  expect(dialogs).toBe(2);
  expect(
    (await page.request.get("/s/" + link.code, { maxRedirects: 0 })).status(),
  ).toBe(410);
  if (await page.getByRole("button", { name: "展开菜单" }).isVisible())
    await page.getByRole("button", { name: "展开菜单" }).click();
  await page.getByRole("button", { name: "退出登录", exact: true }).click();
  await expect(page.getByRole("button", { name: "登录工作台" })).toBeVisible();
});
