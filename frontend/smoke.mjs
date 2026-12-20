import { chromium } from "playwright-core";
import { demoPassword } from "./demo.mjs";
import assert from "node:assert/strict";
import { createServer } from "vite";
const server = await createServer({
  server: { port: 5192, host: "127.0.0.1", strictPort: true },
});
await server.listen();
let browser;
try {
  browser = await chromium.launch({
    channel: process.env.BROWSER_CHANNEL || "msedge",
    headless: true,
  });
  for (const role of ["student", "ta", "instructor"]) {
    const page = await browser.newPage({
      viewport: { width: role === "student" ? 390 : 1280, height: 860 },
    });
    page.setDefaultTimeout(8000);
    const errors = [];
    page.on("pageerror", (e) => errors.push(e.message));
    await page.goto("http://127.0.0.1:5192/instructor");
    await page.waitForURL("**/login");
    await page.fill("[name=email]", role + "@vivaflow.dev");
    await page.fill("[name=password]", demoPassword(role));
    await page.getByText("Sign in →").click();
    await page.waitForURL("**/" + role);
    if (role === "student") {
      await page.goto("http://127.0.0.1:5192/instructor");
      await page.waitForURL("**/student");
    }
    await page.locator(".card").first().click();
    await page.waitForSelector(
      role === "student" ? "main section" : "main details",
    );
    await page.reload();
    await page.waitForSelector(
      role === "student" ? "main section" : "main details",
    );
    assert.ok(
      await page.evaluate(
        () => document.documentElement.scrollWidth <= innerWidth,
      ),
    );
    await page.locator("nav a").last().click();
    await page.getByText(/User ID/).waitFor();
    if (role === "ta") {
      await page.evaluate(() =>
        sessionStorage.setItem("vf.token", "invalid-test-token"),
      );
      await page.reload();
      await page.getByText(/sign-in expired/i).waitFor();
    } else await page.getByText("Sign out").click();
    await page.waitForURL("**/login");
    assert.deepEqual(errors, []);
    console.log(role, "passed");
    await page.close();
  }
  await simulatedWorkflow(browser);
} finally {
  await browser?.close();
  await server.close();
}

async function simulatedWorkflow(browser) {
  const page = await browser.newPage();
  page.setDefaultTimeout(6000);
  page.on("dialog", (dialog) => dialog.accept());
  page.on("pageerror", (error) => console.error(error.message));
  let role = "student",
    active = false,
    score;
  const slot = {
    id: 3,
    lane_id: 2,
    slot_number: 1,
    status: "open",
    scheduled_start: "2026-12-21T04:00:00Z",
  };
  const session = {
    id: 1,
    title: "Practice",
    course_code: "CSC336",
    status: "open",
    slot_duration_mins: 10,
    lanes: [{ id: 2, lane_order: 1, ta_full_name: "Demo TA" }],
    slots: [slot],
    rubric_criteria: [
      { id: 4, title: "Code", max_score: 10, weight_percent: 100 },
    ],
  };
  await page.route("**/api/v1/**", (route) => {
    const request = route.request();
    const path = new URL(request.url()).pathname.split("/api/v1")[1];
    const send = (json) => route.fulfill({ json });
    const missing = () =>
      route.fulfill({ status: 404, json: { error: { message: "Missing" } } });
    switch (path) {
      case "/auth/login":
        return send({ access_token: "mock" });
      case "/auth/me":
        return send({ id: 1, role, full_name: "Demo" });
      case "/sessions":
        return send([session]);
      case "/sessions/1":
        return active && role === "student" ? missing() : send(session);
      case "/sessions/1/me/slot":
        return slot.student_id ? send(slot) : missing();
      case "/sessions/1/slots/3/book":
        slot.student_id = 1;
        slot.status = "waiting";
        return send(slot);
      case "/sessions/1/me/live":
        return send({ slot, position: 1 });
      case "/sessions/1/slots/3/check-in":
        slot.status = "checked_in";
        return send(slot);
      case "/sessions/1/lanes/2/queue":
        if (session.status === "completed")
          return route.fulfill({
            status: 409,
            json: { error: { code: "session_not_active", message: "Closed" } },
          });
        return send({
          slots: [slot],
          next_unresolved_slot_id: 3,
          lane_order: 1,
        });
      case "/sessions/1/slots/3/start":
        slot.status = "in_progress";
        return send(slot);
      case "/sessions/1/slots/3/evaluation":
        return score ? send(score) : missing();
      case "/sessions/1/slots/3/complete":
        score = request.postDataJSON();
        slot.status = "completed";
        return send(slot);
      default:
        return send([]);
    }
  });
  const click = (text) => page.getByText(text, { exact: true }).click();
  async function login() {
    await page.fill("[name=email]", "demo@example.com");
    await page.fill("[name=password]", "example123");
    await click("Sign in →");
    await page.locator(".card").click();
  }
  await page.goto("http://127.0.0.1:5192/login");
  await login();
  await page.locator("section form button").click();
  await page.getByText("Cancel booking").waitFor();
  active = true;
  session.status = "active";
  await click("Refresh");
  await click("Check in");
  await page.getByText("checked in", { exact: true }).waitFor();
  await click("Sign out");
  role = "ta";
  await login();
  await click("Start viva");
  await page.fill('[name="4"]', "8");
  await click("Finalize and complete");
  await page.locator(".badge.completed").waitFor();
  assert.deepEqual(score.criterion_scores, [
    { criterion_id: 4, awarded_score: 8 },
  ]);
  session.status = "completed";
  await page
    .locator("main > .row .badge.completed")
    .waitFor({ timeout: 10000 });
  assert.equal(await page.locator("article").count(), 0);
  console.log(
    "Simulated booking, Check-in, start, grading and queue closure passed",
  );
  await page.close();
}
