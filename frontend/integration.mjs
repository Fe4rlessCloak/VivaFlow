// Opt-in real writes. All changes target the Evaluation Session created in this run.
import { chromium } from "playwright-core";
import assert from "node:assert/strict";
import { createServer } from "vite";
import { demoPassword } from "./demo.mjs";

const origin = "http://127.0.0.1:5193";
const server = await createServer({
  server: { port: 5193, host: "127.0.0.1", strictPort: true },
});
await server.listen();
let browser;
const errors = [];
const click = (page, text) =>
  page.getByText(text, { exact: true }).first().click();
const visible = (page, text) =>
  page.getByText(text, { exact: true }).first().waitFor();
async function login(role) {
  const page = await browser.newPage();
  page.setDefaultTimeout(13000);
  page.on("dialog", (d) => d.accept());
  page.on("pageerror", (e) => errors.push(e.message));
  page.on("response", async (r) => {
    if (r.status() >= 400 && r.status() !== 404)
      console.log(
        r.status(),
        new URL(r.url()).pathname,
        await r.text().catch(() => ""),
      );
  });
  await page.goto(origin + "/login");
  await page.fill("[name=email]", role + "@vivaflow.dev");
  await page.fill("[name=password]", demoPassword(role));
  await click(page, "Sign in →");
  await page.waitForURL("**/" + role);
  return page;
}
async function request(page, path, method = "GET", body) {
  return page.evaluate(
    async (args) => {
      const { api } = await import("/src/api.js");
      return api(...args);
    },
    [path, method, body],
  );
}
async function fill(scope, values) {
  for (const [field, value] of Object.entries(values))
    await scope.locator('[name="' + field + '"]').fill(String(value));
}
try {
  browser = await chromium.launch({
    channel: process.env.BROWSER_CHANNEL || "msedge",
  });
  const [owner, ta, student] = await Promise.all(
    ["instructor", "ta", "student"].map(login),
  );
  const assistant = await request(ta, "/auth/me");
  const profile = await request(student, "/auth/me");
  const now = Date.now();
  const local = (minutes) =>
    new Date(now + (minutes - new Date().getTimezoneOffset()) * 60000)
      .toISOString()
      .slice(0, 16);
  const title = "Frontend integration " + now;
  await owner.getByText(/New Evaluation Session/).click();
  await fill(owner, {
    title,
    course_code: "CSC336",
    start_time: local(-1),
    end_time: local(119),
    submission_deadline: local(-60),
    slot_duration_mins: 10,
    grace_minutes: 60,
    penalty_tiers: "0=10",
  });
  await click(owner, "Save draft");
  await owner.waitForURL(/instructor\/\d+$/);
  const id = Number(owner.url().split("/").pop());
  const base = "/sessions/" + id;
  assert.equal((await request(owner, base)).title, title);
  console.log("Created test Evaluation Session", id);
  const rubric = owner.locator("section").filter({ hasText: "Add criterion" });
  await fill(rubric, { title: "Code", max_score: 10, weight_percent: 90 });
  await click(owner, "Add criterion");
  await click(owner, "Edit criterion");
  await fill(rubric.locator("details"), { weight_percent: 100 });
  await click(owner, "Save criterion");
  await visible(owner, "Rubric · 100 / 100%");
  await fill(owner, { ta_id: assistant.id });
  await click(owner, "Add Lane");
  await fill(owner, { after_slot_number: 5, duration_mins: 5 });
  await click(owner, "Schedule Break");
  await owner.getByText(/After Slot 5 · 5 min/).waitFor();
  await click(owner, "Publish Evaluation Session");
  await visible(owner, "Start Evaluation Session");
  console.log("Configuration and publish passed");
  await student.goto(origin + "/student/" + id);
  const first = student.locator("section form button").first();
  await first.click();
  await click(student, "Cancel booking");
  await student.getByText(/Choose one available Slot/).waitFor();
  await first.click();
  await visible(student, "Cancel booking");
  const slot = await request(student, base + "/me/slot");
  const second = (await request(owner, base)).slots.filter(
    (s) => s.status === "open",
  )[0];
  const [peer] = await request(
    owner,
    "/students?search=student2%40vivaflow.dev",
  );
  await request(owner, base + "/slots/" + second.id + "/assignment", "PUT", {
    student_id: peer.id,
  });
  const automatic = await request(ta, base + "/auto-assign", "POST", {
    entries: ["student3@vivaflow.dev"],
  });
  assert.equal(automatic.summary.assigned, 1);
  await click(owner, "Submission Imports");
  await owner
    .locator("[type=file]")
    .setInputFiles({
      name: "test.csv",
      mimeType: "text/csv",
      buffer: Buffer.from(
        "reg_no,submitted_at\n" +
          profile.registration_number +
          "," +
          new Date().toISOString() +
          "\n",
      ),
    });
  await click(owner, "Upload CSV");
  await owner.getByText(/1 of 1 applied/).waitFor();
  await click(owner, "Start Evaluation Session");
  await visible(owner, "Complete Evaluation Session");
  await student.reload();
  await click(student, "Check in");
  await visible(student, "checked in");
  console.log("Book, cancel, rebook, assign, import and Check-in passed");
  const lane = base + "/lanes/" + slot.lane_id;
  const peerPath = base + "/slots/" + second.id;
  const override = { reason: "Local integration exercise" };
  await request(
    ta,
    base + "/slots/" + automatic.entries[0].slot_id + "/no-show",
    "POST",
    override,
  );
  const moved = await request(ta, peerPath + "/requeue", "POST", override);
  assert.equal(moved.requeue_count, 1);
  for (const [action, status] of [
    ["no-show", "no_show"],
    ["reinstate", "waiting"],
    ["no-show", "no_show"],
  ]) {
    assert.equal(
      (await request(ta, peerPath + "/" + action, "POST", override)).status,
      status,
    );
  }
  const live = () => request(student, base + "/me/live");
  const before = await live();
  const pause = await request(ta, lane + "/live-breaks", "POST", {
    duration_mins: 5,
  });
  await student.getByText(/Break until/).waitFor();
  const during = await live();
  assert.ok(
    during.on_break &&
      Date.parse(during.estimated_start) > Date.parse(before.estimated_start),
  );
  await request(ta, lane + "/live-breaks/" + pause.id + "/end", "POST");
  console.log(
    "Re-queue, No-show, reinstate, Break and polled ETA change passed",
  );
  await ta.goto(origin + "/ta/" + id);
  await click(ta, "Start viva");
  const score = ta.locator("article").filter({ hasText: "Save draft" });
  const criterion = (await request(owner, base)).rubric_criteria[0];
  await fill(score, { [criterion.id]: 8, feedback_notes: "Integration check" });
  const saved = ta.waitForResponse(
    (r) => r.request().method() === "PUT" && r.url().endsWith("/evaluation"),
  );
  await click(ta, "Save draft");
  const ev = base + "/slots/" + slot.id + "/evaluation";
  assert.ok((await saved).ok());
  await visible(ta, "Draft saved.");
  assert.equal((await request(ta, ev)).feedback_notes, "Integration check");
  await click(ta, "Finalize and complete");
  await visible(student, "72 / 100");
  await student.getByText(/Late Penalty 10%/).waitFor();
  assert.ok(
    !("feedback_notes" in (await request(student, base + "/me/evaluation"))),
  );
  console.log("Scoring, private result and Late Penalty passed");
  await request(owner, ev + "/corrections", "POST", {
    feedback_notes: "Reviewed",
    reason: "Integration check",
  });
  assert.ok((await request(owner, ev + "/audit-logs")).length);
  await click(owner, "Update reports");
  await visible(owner, "Score distribution · 1 finalized");
  assert.equal(
    (await request(owner, base + "/analytics")).per_ta[0].average_final_score,
    72,
  );
  const download = owner.waitForEvent("download");
  await click(owner, "Download grades CSV");
  const csv = await (await download).createReadStream();
  let contents = "";
  for await (const chunk of csv) contents += chunk;
  assert.ok(contents.includes(profile.registration_number));
  assert.equal(
    await student.evaluate(
      async (path) =>
        (
          await fetch("/api/v1" + path, {
            headers: {
              Authorization: "Bearer " + sessionStorage.getItem("vf.token"),
            },
          })
        ).status,
      base + "/analytics",
    ),
    403,
  );
  const finished = owner.waitForResponse(
    (r) =>
      r.request().method() === "POST" && r.url().endsWith(base + "/complete"),
  );
  await click(owner, "Complete Evaluation Session");
  assert.ok((await finished).ok());
  await owner.locator("main > .row .badge.completed").waitFor();
  assert.equal((await request(owner, base)).status, "completed");
  assert.deepEqual(errors, []);
  console.log(
    "Correction, audit, reports, grade export, access denial and completion passed",
  );
} finally {
  await browser?.close();
  await server.close();
}
