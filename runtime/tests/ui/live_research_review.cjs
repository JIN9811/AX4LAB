// Replay captured ASGI exchanges with all network requests intercepted before transport.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const {chromium} = require("playwright-core");

(async () => {
  const output = process.argv[2];
  const restored = process.argv.includes("--restored");
  const full = !restored && fs.existsSync(path.join(output, "live-browser.json"));
  const e = JSON.parse(fs.readFileSync(path.join(output, restored ? "restarted-browser.json" : full ? "live-browser.json" : "live-before.json")));
  const browser = await chromium.launch({executablePath:process.env.CHROMIUM_EXECUTABLE,
    args:["--disable-gpu", "--disable-background-networking", "--disable-dev-shm-usage"]});
  try {
    for (const width of [1280, 390]) {
      const context = await browser.newContext({viewport:{width, height:900}, serviceWorkers:"block"});
      const page = await context.newPage();
      const errors = [], postedBodies = [];
      page.on("pageerror", error => errors.push(error.message));
      let session = restored ? e.session : full ? e.initial : e.reviewed.session;
      let messages = 0, approvals = 0, drop = false;
      const writes = [];
      await context.route("**/*", async route => {
        const req = route.request(), url = new URL(req.url());
        if (req.method() === "POST") writes.push(url.pathname);
        if (url.origin !== "http://live.invalid") return route.abort();
        if (url.pathname === "/live") return route.fulfill({contentType:"text/html", body:e.html});
        if (url.pathname === "/api/planning/session") return route.fulfill({json:session});
        if (url.pathname === "/api/planning/message") {
          if (drop) return route.abort("failed");
          const body = req.postDataJSON();
          postedBodies.push(body);
          assert.equal(body.message, e.turns[messages]);
          if (messages >= 2) assert.equal(body.expected_pending_id, session.state.pending_request.pending_id);
          const response = [e.collection, e.reviewed, e.edited, e.admitted][messages++];
          session = response.session;
          return route.fulfill({json:response});
        }
        if (url.pathname === e.approval_url) {
          assert.equal(req.postDataJSON().decision, "approved");
          approvals++;
          session = e.after;
          return route.fulfill({json:e.resolved});
        }
        if (url.pathname.startsWith("/static/")) {
          const file = path.resolve("web", "." + url.pathname);
          if (file.startsWith(path.resolve("web/static") + path.sep) && fs.existsSync(file)) return route.fulfill({path:file});
        }
        return route.fulfill({status:503, json:{detail:"Outside offline Live conversation rehearsal"}});
      });
      const navigate = async () => {
        await page.goto("http://live.invalid/live");
        await page.keyboard.press("Escape");
      };
      await navigate();
      const input = page.locator("#planning-message-input");
      const take = async name => {
        if (!await page.locator("dialog[open]").count()) await input.scrollIntoViewIfNeeded();
        await page.screenshot({path:path.join(output, name + "-" + width + ".png")});
      };
      if (restored) {
        const pending = session.state.pending_request;
        const panel = page.locator("#live-research-review");
        await page.getByRole("button", {name:"Review setup and route"}).click();
        assert.equal(await panel.getAttribute("data-pending-id"), pending.pending_id);
        const text = await panel.innerText();
        assert.match(text, /50% compression/);
        assert.match(text, /TPU 68D/);
        assert.ok(text.includes(pending.request.review.graph.id));
        await take("restored-review");
        assert.ok(!writes.some(p => p.includes("/approvals/") || p === "/api/planning/message" || p === "/api/run/start"));
      } else if (!full) {
        await take("before");
      } else {
        const panel = page.locator("#live-research-review");
        const send = async text => {
          await input.fill(text);
          const settled = page.waitForFunction(() => !planningMessageSubmitInFlight);
          await settled;
          const posted = page.waitForRequest(r => r.url().endsWith("/api/planning/message"));
          await input.press("Control+Enter");
          await posted;
          await page.waitForFunction(() => !planningMessageSubmitInFlight);
        };
        await send(e.turns[0]);
        await page.locator("#planning-chat-log").getByText("Which material and specimen dimensions should we use?").first().waitFor();
        await send(e.turns[1]);
        await page.getByRole("button", {name:"Review setup and route"}).click();
        assert.match(await panel.innerText(), /TPU 68D/);
        assert.match(await panel.innerText(), /atr_closed_loop/);
        await take("review");
        await navigate();
        await page.getByRole("button", {name:"Review setup and route"}).click();
        assert.match(await panel.innerText(), /50% compression/);
        await panel.getByRole("button", {name:"Close review"}).click();
        await send(e.turns[2]);
        await page.waitForFunction(() => document.querySelector("#live-research-review").textContent.includes("TPU 95A"));
        assert.equal(approvals, 0);
        await send(e.turns[3]);
        await navigate();
        await page.getByRole("button", {name:"Approval required · design"}).click();
        const approve = panel.getByRole("button", {name:"Approve this runtime gate"});
        await approve.waitFor();
        assert.ok((await panel.innerText()).includes(e.gate.state.module_approval.binding.vision_preparation.target_digest));
        assert.equal(await panel.getByRole("button", {name:"Cancel this runtime gate"}).getAttribute("data-decision"), "cancelled");
        await approve.scrollIntoViewIfNeeded();
        assert.ok(await approve.evaluate(el => {const r=el.getBoundingClientRect(); return r.left>=0 && r.right<=innerWidth+1;}));
        await take("approval");
        await approve.click();
        await panel.waitFor({state:"hidden"});
        drop = true;
        await send("Can you summarize?");
        assert.equal(approvals,1);
        assert.equal(messages,4);
        assert.match(await page.locator("#planning-chat-status").innerText(), /unconfirmed/i);
      }
      if (full) fs.writeFileSync(path.join(output, `live-posts-${width}.json`), JSON.stringify(postedBodies));
      assert.deepEqual(errors, []);
      console.log(width + "px " + (restored ? "PASS recovered review, exact pending ID, no consent submitted" : full ? "PASS collection, edit, reload, explicit approval, delivery failure" : "baseline captured"));
      await context.close();
    }
  } finally {await browser.close();}
})().catch(error => {console.error(error); process.exitCode=1;});
