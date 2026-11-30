import { test, expect } from "@playwright/test";

const endpoint = "**/api/v1/site-config";
const icp = {
  visible: true,
  text: "示例ICP备案号",
  url: "https://beian.miit.gov.cn/",
};
const psb = {
  visible: true,
  text: "示例公网备案号",
  url: "https://beian.mps.gov.cn/#/query/webSearch",
};

test("登录页备案号、小警徽及查询链接", async ({ page }, testInfo) => {
  await page.goto("/");
  const footer = page.getByRole("contentinfo");
  await expect(
    footer.getByRole("link", { name: icp.text, exact: true }),
  ).toHaveAttribute("href", icp.url);
  const police = footer.getByRole("link", { name: psb.text, exact: true });
  await expect(police).toHaveAttribute("href", psb.url);
  await expect(page.locator(".toast-message.error")).toHaveCount(0);
  await expect(police).toHaveAttribute("target", "_blank");
  await expect(police).toHaveAttribute("rel", "noopener noreferrer");
  const badge = police.locator("img");
  await expect(badge).toBeVisible();
  expect(
    await badge.evaluate(
      (image: HTMLImageElement) => image.complete && image.naturalWidth > 0,
    ),
  ).toBe(true);
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= innerWidth,
    ),
  ).toBe(true);
  await footer.scrollIntoViewIfNeeded();
  await footer.screenshot({
    path: `../docs/screenshots/${testInfo.project.name}-registration-footer.png`,
  });
});

test("公开失效提示页无需登录也显示备案", async ({ page }) => {
  const response = await page.goto("/s/footer-missing-test");
  expect(response?.status()).toBe(404);
  await expect(page.getByRole("heading", { name: "链接不存在" })).toBeVisible();
  await expect(
    page.getByRole("link", { name: psb.text, exact: true }),
  ).toBeVisible();
  await expect(page.locator('footer img[src="/psb-badge.png"]')).toBeVisible();
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= innerWidth,
    ),
  ).toBe(true);
});

test("备案项独立开关和空文字隐藏", async ({ page }) => {
  for (const [first, second] of [
    [{ ...icp, visible: false }, psb],
    [icp, { ...psb, visible: false }],
    [icp, { ...psb, text: "" }],
  ]) {
    await page.route(endpoint, (route) =>
      route.fulfill({ json: { icp: first, psb: second } }),
    );
    await page.goto("/");
    await expect(page.locator(".footer-registration")).toBeVisible();
    await expect(page.locator(".icp-link")).toHaveCount(
      first.visible && !!first.text ? 1 : 0,
    );
    await expect(page.locator(".psb-link img")).toHaveCount(
      second.visible && !!second.text ? 1 : 0,
    );
    await page.unroute(endpoint);
  }
});

test("长备案文字自动换行且不产生横向溢出", async ({ page }) => {
  await page.route(endpoint, (route) =>
    route.fulfill({
      json: { icp, psb: { ...psb, text: "公安备案测试".repeat(30) } },
    }),
  );
  await page.goto("/");
  await expect(page.locator(".psb-link")).toBeVisible();
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= innerWidth,
    ),
  ).toBe(true);
});

test("备案文字按文本渲染，异常地址不生成链接", async ({ page }) => {
  const malicious = '<img src=x onerror="window.footerInjected=true">';
  await page.route(endpoint, (route) =>
    route.fulfill({
      json: {
        icp,
        psb: { ...psb, text: malicious, url: "javascript:alert(1)" },
      },
    }),
  );
  await page.goto("/");
  await expect(page.locator(".psb-text")).toHaveText(malicious);
  await expect(page.locator(".psb-link")).toHaveCount(0);
  expect(
    await page.evaluate(() => (window as any).footerInjected),
  ).toBeUndefined();
});
