// Replay real same-origin page/API captures. Every request is intercepted before transport.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const {chromium} = require("playwright-core");

(async () => {
  const [file, output] = process.argv.slice(2);
  const evidence = JSON.parse(fs.readFileSync(file, "utf8"));
  const browser = await chromium.launch({executablePath: process.env.CHROMIUM_EXECUTABLE, headless: true,
    args: ["--disable-gpu", "--disable-background-networking", "--disable-dev-shm-usage"]});
  try {
    for (const width of [1280, 390]) {
      const context = await browser.newContext({viewport:{width, height:900}, serviceWorkers:"block"});
      const page = await context.newPage();
      const messages = [];
      const errors = [];
      page.on("pageerror", e => errors.push(e.message));
      await context.route("**/*", route => {
        const req = route.request(), url = new URL(req.url());
        if (url.origin !== "http://design.invalid") return route.abort();
        if (url.pathname === "/design") return route.fulfill({contentType:"text/html", body:evidence.design});
        if (url.pathname === "/live") {
          assert.deepEqual(Object.fromEntries(url.searchParams), {design_profile_id:evidence.pin.design_profile_id,
            design_profile_revision:String(evidence.pin.design_profile_revision)});
          return route.fulfill({contentType:"text/html", body:evidence.live});
        }
        if (url.pathname === "/api/planning/message") {
          messages.push(req.postDataJSON());
          return route.fulfill({json:evidence.reply});
        }
        if (url.pathname.startsWith("/static/")) {
          const file = path.resolve("web", "." + url.pathname);
          if (file.startsWith(path.resolve("web/static") + path.sep) && fs.existsSync(file)) {
            return route.fulfill({path:file});
          }
        }
        if (req.method() === "GET" && evidence.api[url.pathname]) return route.fulfill({json:evidence.api[url.pathname]});
        if (req.method() === "GET" && url.pathname.endsWith("/icon")) return route.fulfill({status:204});
        // Other Live services, bootstrap and devices are unavailable during offline rehearsal.
        return route.fulfill({status:503, json:{detail:"Outside the offline Design rehearsal"}});
      });
      await page.goto("http://design.invalid/design");
      assert.match(await page.title(), /Design/);
      const link = page.locator("#profile-to-live");
      assert.ok(!await link.isVisible());
      await page.locator("#profile-select").selectOption(evidence.pin.design_profile_id);
      await link.waitFor();
      assert.match(await link.innerText(), /saved revision 1/);
      await link.scrollIntoViewIfNeeded();
      assert.ok(await link.evaluate(el => el.getBoundingClientRect().right <= innerWidth + 1));
      await page.locator("section[aria-label=Profiles]").screenshot({path:path.join(output, `profile-${width}.png`)});
      await link.click();
      await page.waitForURL("**/live?**");
      await page.keyboard.press("Escape");
      const input = page.locator("#planning-message-input");
      assert.equal(await input.inputValue(), evidence.message.message);
      assert.equal(messages.length, 0);
      await input.scrollIntoViewIfNeeded();
      await input.screenshot({path:path.join(output, `draft-${width}.png`)});
      const posted = page.waitForRequest(r => r.url().endsWith("/api/planning/message"));
      await input.press("Control+Enter");
      await posted;
      assert.equal(messages.length, 1);
      assert.equal(messages[0].message, evidence.message.message);
      assert.deepEqual(messages[0].constraints.design_workspace_selection, evidence.pin);
      assert.deepEqual(errors, []);
      console.log(`${width}px PASS: saved profile, pinned Live draft, no automatic submission, original composer POST`);
      await context.close();
    }
  } finally { await browser.close(); }
})().catch(err => { console.error(err); process.exitCode = 1; });
