// Run only with the isolated agent-gui-test server and GUI proxy on 9079.
const assert = require("node:assert/strict");
const { execFileSync } = require("node:child_process");
const { chromium } = require(
  process.env.PLAYWRIGHT_MODULE ||
    "/home/bulat/.local/share/agent-terminal/tmuxy/node_modules/playwright",
);
const tm = (...args) =>
  execFileSync("tmux", ["-L", "agent-gui-test", ...args], {
    encoding: "utf8",
  }).trim();
(async () => {
  const before = tm(
    "list-windows",
    "-t",
    "projects",
    "-F",
    "#{window_id}",
  ).split("\n");
  const browser = await chromium.launch({
    headless: true,
    executablePath: "/opt/google/chrome/chrome",
  });
  const page = await browser.newPage({
    viewport: { width: 1400, height: 900 },
  });
  const errors = [];
  page.on("pageerror", (e) => errors.push(e.message));
  try {
    await page.goto("http://127.0.0.1:9079/?session=projects");
    await page.locator(".agent-tab").first().waitFor();
    const metadata = await page.evaluate(() =>
      fetch("/agent/state").then((r) => r.json()),
    );
    assert.deepEqual(
      metadata.windows.map((w) => w.id),
      before,
      "Proxy must point at isolated test server",
    );
    await page.waitForFunction(
      () => document.querySelectorAll(".pane-layout-item").length > 0,
    );
    await page.locator(".agent-tab").first().click();
    await page.waitForTimeout(1200);
    await page.locator(".agent-collapse").first().click();
    await page.waitForFunction(
      () => document.querySelector(".agent-collapse").textContent === "▸",
    );
    await page.keyboard.press("Control+Tab");
    await page.waitForTimeout(1200);
    assert.notEqual(
      tm("display-message", "-t", "projects", "-p", "#{window_id}"),
      metadata.windows[0].id,
      "Collapsed tabs are skipped",
    );
    await page.keyboard.press("Control+Shift+P");
    await page.locator(".agent-search").fill("test");
    await page.locator(".agent-result").first().click();
    await page.waitForFunction(
      () => document.querySelector(".agent-collapse").textContent === "▾",
    );
    assert.equal(
      tm("display-message", "-t", "projects", "-p", "#{window_id}"),
      metadata.windows[0].id,
    );
    await page.setViewportSize({ width: 600, height: 800 });
    await page.locator(".agent-tab").first().click({ button: "right" });
    const rect = await page.locator(".agent-menu").boundingBox();
    assert(rect.width > 200 && rect.x >= 0 && rect.x + rect.width <= 600);
    assert.equal(await page.locator(".agent-menu button").count(), 3);
    assert.equal(
      await page.locator(".agent-menu strong").innerText(),
      metadata.windows[0].title,
    );
    await page.keyboard.press("Escape");
    await page.keyboard.press("Control+Shift+B");
    assert.equal(await page.locator(".agent-sidebar").isVisible(), false);
    await page.keyboard.press("Control+Shift+B");
    assert.equal(await page.locator(".agent-sidebar").isVisible(), true);
    assert.equal(tm("show-options", "-gv", "prefix"), "C-b");
    assert.equal(tm("show-options", "-gv", "status"), "off");
    assert.deepEqual(errors, []);
    console.log(
      "Collapse/skip, picker/reveal, narrow context menu, sidebar toggle, preserved bindings: OK",
    );
  } finally {
    await browser.close();
  }
})().catch((e) => {
  console.error(e);
  process.exitCode = 1;
});
