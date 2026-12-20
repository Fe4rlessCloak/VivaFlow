// Opt-in real writes. All changes target the Evaluation Session created in this run.
import assert from "node:assert/strict";
import { demoPassword } from "./demo.mjs";
import {
  clickText,
  launchBrowser,
  signIn,
  startVite,
  trackPageErrors,
  waitForText,
} from "./browserTestSupport.mjs";

const { server, origin } = await startVite(5193);
let browser;
const errors = [];
const click = (page, text) => clickText(page, text);
const visible = (page, text) => waitForText(page, text);
async function login(role) {
  const page = await browser.newPage();
  page.setDefaultTimeout(13000);
  page.on("dialog", (d) => d.accept());
  trackPageErrors(page, errors);
  page.on("response", async (r) => {
    if (r.status() >= 400 && r.status() !== 404)
      console.log(
        r.status(),
        new URL(r.url()).pathname,
        await r.text().catch(() => ""),
      );
  });
  await signIn(page, origin, role, demoPassword(role));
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
async function detailsBySummary(scope, summaryText) {
  const summary = scope
    .locator("summary")
    .filter({ hasText: summaryText })
    .first();
  await summary.waitFor();
  const details = summary.locator("xpath=..");
  if (!(await details.evaluate((el) => el.open))) await summary.click();
  return details;
}
async function queueArticle(page, registrationNumber) {
  const article = page
    .locator("article")
    .filter({ hasText: registrationNumber })
    .first();
  await article.waitFor();
  return article;
}
function badgeWithExactText(scope, className, text) {
  const escaped = text.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  return scope
    .locator(".badge." + className)
    .filter({ hasText: new RegExp("^" + escaped + "$") });
}
function statusBadge(scope, status) {
  return badgeWithExactText(scope, status, status.replaceAll("_", " "));
}
async function overrideSlot(
  page,
  registrationNumber,
  buttonLabel,
  action,
  reason,
) {
  const article = await queueArticle(page, registrationNumber);
  const details = await detailsBySummary(article, "Queue override");
  await details.locator('[name="reason"]').fill(reason);
  const responsePromise = page.waitForResponse((r) => {
    const req = r.request();
    return (
      req.method() === "POST" &&
      new URL(req.url()).pathname.endsWith("/" + action)
    );
  });
  await details.getByText(buttonLabel, { exact: true }).click();
  const response = await responsePromise;
  assert.ok(
    response.ok(),
    `${buttonLabel} failed with ${response.status()}: ${await response.text()}`,
  );
  return article;
}
try {
  browser = await launchBrowser();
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
  const openSession = await request(owner, base);
  const second = openSession.slots.filter((s) => s.status === "open")[0];
  const [peer] = await request(
    owner,
    "/students?search=student2%40vivaflow.dev",
  );
  // Manual assignment through the instructor Lane "Assign" form.
  const ownerRefreshed = owner.waitForResponse(
    (r) =>
      r.request().method() === "GET" &&
      new URL(r.url()).pathname.endsWith(base),
  );
  await click(owner, "Refresh");
  await ownerRefreshed;
  const lane = openSession.lanes.find((item) => item.id === second.lane_id);
  const laneDetails = await detailsBySummary(
    owner,
    `Lane ${lane.lane_order} · TA #${assistant.id}`,
  );
  const assignRow = laneDetails
    .locator(".row")
    .filter({ hasText: `Slot ${second.slot_number} ·` })
    .first();
  await assignRow.waitFor();
  await assignRow.locator('[name="student_id"]').fill(String(peer.id));
  const assignedResponse = owner.waitForResponse(
    (r) =>
      r.request().method() === "PUT" &&
      new URL(r.url()).pathname.endsWith(
        `/slots/${second.id}/assignment`,
      ),
  );
  await assignRow.getByText("Assign", { exact: true }).click();
  assert.ok((await assignedResponse).ok());
  await owner
    .locator(".row")
    .filter({ hasText: `Slot ${second.slot_number} ·` })
    .filter({ hasText: `Student #${peer.id}` })
    .waitFor();
  assert.equal(
    (await request(owner, base)).slots.find((s) => s.id === second.id)
      .student_id,
    peer.id,
  );
  // Auto-assign through the TA "Assign free Slots" textarea (one entry per line).
  await ta.goto(origin + "/ta/" + id);
  await ta.getByText("Auto-assign", { exact: true }).waitFor();
  const autoDetails = await detailsBySummary(ta, "Auto-assign");
  await autoDetails
    .locator('[name="entries"]')
    .fill("student3@vivaflow.dev");
  const autoResponse = ta.waitForResponse(
    (r) =>
      r.request().method() === "POST" &&
      new URL(r.url()).pathname.endsWith(base + "/auto-assign"),
  );
  await autoDetails.getByText("Assign free Slots", { exact: true }).click();
  const autoResultResponse = await autoResponse;
  assert.ok(autoResultResponse.ok());
  const automatic = await autoResultResponse.json();
  assert.equal(automatic.summary.assigned, 1);
  await ta.getByText(/1 entries · 1 assigned/).waitFor();
  const [autoStudent] = await request(
    owner,
    "/students?search=student3%40vivaflow.dev",
  );
  const autoAssignedSlotId = automatic.entries[0].slot_id;
  assert.equal(
    (await request(owner, base)).slots.find(
      (s) => s.id === autoAssignedSlotId,
    ).student_id,
    autoStudent.id,
  );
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
  const uploadResponse = owner.waitForResponse(
    (r) =>
      r.request().method() === "POST" &&
      new URL(r.url()).pathname.endsWith(base + "/submission-imports"),
  );
  await click(owner, "Upload CSV");
  const uploaded = await uploadResponse;
  assert.ok(
    uploaded.ok(),
    `Upload failed with ${uploaded.status()}: ${await uploaded.text()}`,
  );
  const uploadRecord = await uploaded.json();
  assert.equal(uploadRecord.summary.total, 1);
  assert.equal(uploadRecord.summary.applied, 1);
  assert.equal(uploadRecord.rows.length, 1);
  assert.equal(uploadRecord.rows[0].reg_no, profile.registration_number);
  assert.equal(uploadRecord.rows[0].outcome, "applied");
  const importsDetails = await detailsBySummary(owner, "Submission Imports");
  const latestUpload = importsDetails
    .locator("h2")
    .filter({ hasText: /^Latest upload$/ })
    .locator("xpath=..");
  await latestUpload
    .locator("summary")
    .filter({ hasText: /1 of 1 applied/ })
    .waitFor();
  await latestUpload.getByText(profile.registration_number).waitFor();
  // History remounts and lists the uploaded import alongside Latest upload.
  await importsDetails
    .locator("summary")
    .filter({ hasText: /1 of 1 applied/ })
    .nth(1)
    .waitFor();
  const imports = await request(owner, base + "/submission-imports");
  const listedImport = imports.find((item) => item.id === uploadRecord.id);
  assert.ok(
    listedImport,
    "Uploaded Submission Import missing from history list",
  );
  assert.equal(listedImport.summary.applied, 1);
  assert.equal(listedImport.rows[0].reg_no, profile.registration_number);
  assert.equal(listedImport.rows[0].outcome, "applied");
  await click(owner, "Start Evaluation Session");
  await visible(owner, "Complete Evaluation Session");
  await student.reload();
  await click(student, "Check in");
  await visible(student, "checked in");
  console.log("Book, cancel, rebook, assign, import and Check-in passed");
  // Queue overrides and Live Break through visible TA Queue controls.
  await ta.goto(origin + "/ta/" + id);
  await ta.getByText("Live · 5 second updates").waitFor();
  const slotState = async (slotId) =>
    (await request(owner, base)).slots.find((s) => s.id === slotId);
  const autoArticle = await overrideSlot(
    ta,
    autoStudent.registration_number,
    "Mark No-show",
    "no-show",
    "Integration no-show",
  );
  await statusBadge(autoArticle, "no_show").waitFor();
  assert.equal((await slotState(autoAssignedSlotId)).status, "no_show");
  await overrideSlot(
    ta,
    peer.registration_number,
    "Re-queue",
    "requeue",
    "Local integration requeue",
  );
  const peerArticle = await queueArticle(ta, peer.registration_number);
  await peerArticle
    .locator(".badge.waiting")
    .filter({ hasText: /^Re-queued(?: ×\d+)?$/ })
    .waitFor();
  await statusBadge(peerArticle, "waiting").waitFor();
  let peerSlot = await slotState(second.id);
  assert.equal(peerSlot.status, "waiting");
  assert.equal(peerSlot.requeue_count, 1);
  await overrideSlot(
    ta,
    peer.registration_number,
    "Mark No-show",
    "no-show",
    "Local integration no-show 1",
  );
  await statusBadge(peerArticle, "no_show").waitFor();
  assert.equal((await slotState(second.id)).status, "no_show");
  await overrideSlot(
    ta,
    peer.registration_number,
    "Reinstate",
    "reinstate",
    "Local integration reinstate",
  );
  await statusBadge(peerArticle, "waiting").waitFor();
  assert.equal((await slotState(second.id)).status, "waiting");
  await overrideSlot(
    ta,
    peer.registration_number,
    "Mark No-show",
    "no-show",
    "Local integration no-show 2",
  );
  await statusBadge(peerArticle, "no_show").waitFor();
  assert.equal((await slotState(second.id)).status, "no_show");
  const live = () => request(student, base + "/me/live");
  const before = await live();
  const liveDetails = await detailsBySummary(ta, "Live Break");
  await fill(liveDetails, { duration_mins: 5, note: "Integration break" });
  const postBreakResponse = ta.waitForResponse(
    (r) =>
      r.request().method() === "POST" &&
      new URL(r.url()).pathname.endsWith(`/lanes/${slot.lane_id}/live-breaks`),
  );
  await liveDetails.getByText("Post Break", { exact: true }).click();
  const postBreak = await postBreakResponse;
  assert.ok(postBreak.ok());
  const pause = await postBreak.json();
  assert.ok(pause.id);
  await ta.getByText(/Remembered Live Break ID on this browser/).waitFor();
  assert.equal(
    await ta.evaluate(
      () =>
        Object.keys(localStorage).filter((key) =>
          key.startsWith("vf.break."),
        ).length,
    ),
    1,
  );
  await student.getByText(/Break until/).waitFor();
  const during = await live();
  assert.ok(
    during.on_break &&
      Date.parse(during.estimated_start) > Date.parse(before.estimated_start),
  );
  const activeBreakDetails = await detailsBySummary(ta, "Live Break");
  assert.equal(
    await activeBreakDetails.locator('[name="id"]').inputValue(),
    String(pause.id),
  );
  const endBreakResponse = ta.waitForResponse(
    (r) =>
      r.request().method() === "POST" &&
      new URL(r.url()).pathname.endsWith(`/live-breaks/${pause.id}/end`),
  );
  await activeBreakDetails.getByText("End Break", { exact: true }).click();
  assert.ok((await endBreakResponse).ok());
  await ta.getByText("Post Break", { exact: true }).waitFor();
  await ta.waitForFunction(
    () =>
      Object.keys(localStorage).filter((key) =>
        key.startsWith("vf.break."),
      ).length === 0,
  );
  assert.equal((await live()).on_break, false);
  console.log(
    "Re-queue, No-show, reinstate, Break and polled ETA change passed",
  );
  await click(ta, "Start viva");
  const score = ta.locator("article").filter({ hasText: "Save draft" });
  await score.waitFor();
  const criterion = (await request(owner, base)).rubric_criteria[0];
  await fill(score, {
    [criterion.id]: 8,
    feedback_notes: "Integration check",
  });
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
  // Instructor correction through the visible finalized Evaluation form.
  const ownerReloaded = owner.waitForResponse(
    (r) =>
      r.request().method() === "GET" &&
      new URL(r.url()).pathname.endsWith(base),
  );
  await click(owner, "Refresh");
  await ownerReloaded;
  const ownerArticle = await queueArticle(owner, profile.registration_number);
  await statusBadge(ownerArticle, "completed").waitFor();
  const evaluationDetails = await detailsBySummary(ownerArticle, "Evaluation");
  const correctionForm = evaluationDetails
    .locator("form")
    .filter({ hasText: "Correct Evaluation" });
  await correctionForm.waitFor();
  await correctionForm.locator(`[name="${criterion.id}"]`).fill("9");
  await correctionForm
    .locator('[name="feedback_notes"]')
    .fill("Reviewed after integration");
  await correctionForm
    .locator('[name="reason"]')
    .fill("Integration correction");
  const correctionResponse = owner.waitForResponse(
    (r) =>
      r.request().method() === "POST" &&
      new URL(r.url()).pathname.endsWith("/evaluation/corrections"),
  );
  await correctionForm.getByText("Correct Evaluation", { exact: true }).click();
  const correction = await correctionResponse;
  assert.ok(correction.ok());
  await visible(owner, "Correction recorded.");
  await visible(owner, "Final score 81 · Late Penalty 10%");
  const correctedEvaluation = await request(owner, ev);
  assert.equal(correctedEvaluation.feedback_notes, "Reviewed after integration");
  assert.equal(
    correctedEvaluation.criterion_scores.find(
      (row) => Number(row.criterion_id) === Number(criterion.id),
    ).awarded_score,
    9,
  );
  assert.equal(correctedEvaluation.final_score, 81);
  const auditLogs = await request(owner, ev + "/audit-logs");
  assert.ok(auditLogs.length);
  const auditFields = auditLogs.map((log) => log.field);
  assert.ok(auditFields.includes("criterion_score"));
  assert.ok(auditFields.includes("feedback_notes"));
  assert.ok(auditFields.includes("final_score"));
  assert.equal(
    Number(
      auditLogs.find(
        (log) =>
          log.field === "criterion_score" &&
          Number(log.criterion_id) === Number(criterion.id),
      ).new_value,
    ),
    9,
  );
  assert.ok(
    auditLogs.every((log) => log.reason === "Integration correction"),
  );
  // H3: student Refresh reloads the corrected finalized result.
  await click(student, "Refresh");
  await visible(student, "81 / 100");
  await student.getByText(/Weighted total 90/).waitFor();
  const refreshedResult = await request(student, base + "/me/evaluation");
  assert.equal(refreshedResult.final_score, 81);
  assert.ok(!("feedback_notes" in refreshedResult));
  console.log("Correction, audit and corrected student result refresh passed");
  await click(owner, "Update reports");
  await visible(owner, "Score distribution · 1 finalized");
  assert.equal(
    (await request(owner, base + "/analytics")).per_ta[0].average_final_score,
    81,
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
      r.request().method() === "POST" &&
      new URL(r.url()).pathname.endsWith(base + "/complete"),
  );
  await click(owner, "Complete Evaluation Session");
  assert.ok((await finished).ok());
  await statusBadge(owner.locator("main > .row"), "completed").waitFor();
  assert.equal((await request(owner, base)).status, "completed");
  assert.deepEqual(errors, []);
  console.log(
    "Correction, audit, reports, grade export, access denial and completion passed",
  );
} finally {
  await browser?.close();
  await server.close();
}
