import assert from "node:assert/strict";
import { demoPassword } from "./demo.mjs";
import {
  clickText,
  launchBrowser,
  signIn,
  startVite,
  submitLogin,
  trackPageErrors,
} from "./browserTestSupport.mjs";

const { server, origin } = await startVite(5192);
let browser;
try {
  browser = await launchBrowser();
  for (const role of ["student", "ta", "instructor"]) {
    const page = await browser.newPage({
      viewport: { width: role === "student" ? 390 : 1280, height: 860 },
    });
    page.setDefaultTimeout(8000);
    const errors = trackPageErrors(page);
    await page.goto(origin + "/instructor");
    await page.waitForURL("**/login");
    await submitLogin(page, role, demoPassword(role));
    if (role === "student") {
      await page.goto(origin + "/instructor");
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
  await simulatedWorkflow(browser, origin);
  await simulatedNoShowReinstate(browser, origin);
  await simulatedCorrectedResultRefresh(browser, origin);
  await simulatedDraftSurvivesQueuePollFailure(browser, origin);
} finally {
  await browser?.close();
  await server.close();
}

// Strict API mocks: unexpected routes/methods throw and record a failure; the
// route is aborted so the scenario fails instead of silently receiving [].
function installStrictMock(page, handle) {
  const failures = [];
  page.route("**/api/v1/**", async (route) => {
    const request = route.request();
    const url = new URL(request.url());
    const path = url.pathname.split("/api/v1")[1];
    const method = request.method();
    const expectMethod = (expected) => {
      if (method !== expected)
        throw Error(
          `Unexpected mock method for ${path}: expected ${expected}, got ${method}.`,
        );
    };
    const send = (json) => route.fulfill({ json });
    const status = (code, json) => route.fulfill({ status: code, json });
    const missing = () =>
      status(404, { error: { message: "Missing" } });
    try {
      await handle({
        route,
        request,
        path,
        url,
        method,
        expectMethod,
        send,
        status,
        missing,
      });
    } catch (error) {
      failures.push(error.message);
      console.error("Mock failure:", error.message);
      await route.abort();
    }
  });
  return failures;
}

// Students cannot list active/completed Evaluation Sessions; recover through
// the visible Find my Slot form like the real Active Session flow.
async function openStudentSessionById(page, id = "1") {
  await page.getByText("No Evaluation Sessions on this page.").waitFor();
  assert.equal(await page.locator(".card").count(), 0);
  await page.getByText("My Slots", { exact: true }).waitFor();
  await page.locator('[name="id"]').fill(String(id));
  await clickText(page, "Find my Slot");
  await page.waitForURL(new RegExp("/student/" + id + "$"));
}

async function simulatedWorkflow(browser, origin) {
  const page = await browser.newPage();
  page.setDefaultTimeout(6000);
  page.on("dialog", (dialog) => dialog.accept());
  const errors = trackPageErrors(page);
  let role = "student",
    active = false,
    score,
    failLiveOnce = true;
  const slot = {
    id: 3,
    lane_id: 2,
    slot_number: 1,
    status: "open",
    scheduled_start: "2026-12-21T04:00:00Z",
    requeue_count: 0,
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
  const failures = installStrictMock(page, async (mock) => {
    const {
      request,
      path,
      url,
      expectMethod,
      send,
      status,
      missing,
    } = mock;
    switch (path) {
      case "/auth/login":
        expectMethod("POST");
        return await send({ access_token: "mock" });
      case "/auth/me":
        expectMethod("GET");
        return await send({ id: 1, role, full_name: "Demo" });
      case "/sessions":
        expectMethod("GET");
        return await send([session]);
      case "/sessions/1":
        expectMethod("GET");
        return await (active && role === "student"
          ? missing()
          : send(session));
      case "/sessions/1/me/slot":
        expectMethod("GET");
        return await (slot.student_id ? send(slot) : missing());
      case "/sessions/1/slots/3/book":
        expectMethod("POST");
        slot.student_id = 1;
        slot.status = "waiting";
        return await send(slot);
      case "/sessions/1/me/live":
        expectMethod("GET");
        if (failLiveOnce) {
          failLiveOnce = false;
          return await status(500, {
            error: { code: "server_error", message: "Temporary poll failure" },
          });
        }
        return await send({
          slot: { ...slot },
          position: 1,
          estimated_start: slot.scheduled_start,
          slot_in_progress: false,
          on_break: false,
          break_status: null,
          pending_break_ends_at: null,
        });
      case "/sessions/1/slots/3/check-in":
        expectMethod("POST");
        slot.status = "checked_in";
        return await send(slot);
      case "/sessions/1/lanes/2/queue":
        expectMethod("GET");
        if (session.status === "completed")
          return await status(409, {
            error: { code: "session_not_active", message: "Closed" },
          });
        return await send({
          session_id: 1,
          lane_id: 2,
          lane_order: 1,
          ta_id: 2,
          ta_full_name: "Demo TA",
          session_status: session.status,
          slot_duration_mins: 10,
          now: new Date().toISOString(),
          on_break: false,
          break_ends_at: null,
          break_status: null,
          pending_break_ends_at: null,
          in_progress_slot_id:
            slot.status === "in_progress" ? slot.id : null,
          current_projected_end: null,
          next_unresolved_slot_id: 3,
          slots: [slot],
        });
      case "/sessions/1/lanes/2/queue-events":
        expectMethod("GET");
        return await send([]);
      case "/sessions/1/submission-imports":
        expectMethod("GET");
        return await send([]);
      case "/sessions/1/slots/3/start":
        expectMethod("POST");
        slot.status = "in_progress";
        return await send(slot);
      case "/sessions/1/slots/3/evaluation":
        expectMethod("GET");
        if (!score) return await missing();
        return await send({
          id: 1,
          session_id: 1,
          slot_id: 3,
          evaluator_id: 1,
          finalized: true,
          raw_weighted_score: 80,
          penalty_percent: 0,
          penalty_applied: false,
          penalty_overridden: false,
          final_score: 80,
          feedback_notes: score.feedback_notes ?? null,
          finalized_at: new Date().toISOString(),
          criterion_scores: score.criterion_scores.map((criterion) => ({
            ...criterion,
            title: "Code",
            max_score: 10,
            weight_percent: 100,
            display_order: 1,
          })),
        });
      case "/sessions/1/slots/3/evaluation/audit-logs":
        expectMethod("GET");
        return await send([]);
      case "/sessions/1/slots/3/complete":
        expectMethod("POST");
        score = request.postDataJSON();
        slot.status = "completed";
        return await send(slot);
      default:
        throw Error(
          `Unexpected mock request: ${request.method()} ${url.pathname}${url.search}`,
        );
    }
  });
  const click = (text) => clickText(page, text);
  async function login() {
    await signIn(page, origin, role, demoPassword(role));
    await page.locator(".card").click();
  }
  try {
    await page.goto(origin + "/login");
    await login();
    await page.locator("section form button").click();
    await page.getByText("Cancel booking").waitFor();
    active = true;
    session.status = "active";
    await click("Refresh");
    await page.getByText("Temporary poll failure").waitFor();
    await click("Retry");
    await page.getByText("Check in", { exact: true }).waitFor();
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
    assert.deepEqual(failures, []);
    assert.deepEqual(errors, []);
    console.log(
      "Simulated booking, failed poll/Retry, Check-in, start, grading and queue closure passed",
    );
  } finally {
    await page.close();
  }
}

async function simulatedNoShowReinstate(browser, origin) {
  const page = await browser.newPage();
  page.setDefaultTimeout(9000);
  const errors = trackPageErrors(page);
  let reinstated = false;
  const slot = {
    id: 3,
    lane_id: 2,
    slot_number: 1,
    status: "no_show",
    scheduled_start: "2026-12-21T04:00:00Z",
    requeue_count: 0,
  };
  const session = {
    id: 1,
    title: "Practice",
    course_code: "CSC336",
    status: "active",
    slot_duration_mins: 10,
    lanes: [{ id: 2, lane_order: 1, ta_full_name: "Demo TA" }],
    slots: [slot],
  };
  const live = () => ({
    slot: { ...slot },
    position: 1,
    estimated_start: slot.scheduled_start,
    slot_in_progress: false,
    on_break: false,
    break_status: null,
    pending_break_ends_at: null,
  });
  const failures = installStrictMock(page, async (mock) => {
    const { path, expectMethod, send, missing } = mock;
    switch (path) {
      case "/auth/login":
        expectMethod("POST");
        return await send({ access_token: "mock" });
      case "/auth/me":
        expectMethod("GET");
        return await send({ id: 1, role: "student", full_name: "Demo" });
      case "/sessions":
        expectMethod("GET");
        return await send([]);
      case "/sessions/1":
        expectMethod("GET");
        return await missing();
      case "/sessions/1/me/slot":
        expectMethod("GET");
        return await send(slot);
      case "/sessions/1/me/live":
        expectMethod("GET");
        if (reinstated) slot.status = "waiting";
        return await send(live());
      default:
        throw Error(`Unexpected mock request: ${mock.method} ${mock.path}`);
    }
  });
  try {
    await signIn(page, origin, "student", demoPassword("student"));
    await openStudentSessionById(page, "1");
    await page
      .getByText("Watching for staff to reinstate your Slot.")
      .waitFor();
    reinstated = true;
    await page.getByText("Check in", { exact: true }).waitFor();
    assert.deepEqual(failures, []);
    assert.deepEqual(errors, []);
    console.log("Simulated No-show reinstate polling passed");
  } finally {
    await page.close();
  }
}

async function simulatedCorrectedResultRefresh(browser, origin) {
  const page = await browser.newPage();
  page.setDefaultTimeout(8000);
  const errors = trackPageErrors(page);
  let corrected = false;
  const slot = {
    id: 3,
    lane_id: 2,
    slot_number: 1,
    status: "completed",
    scheduled_start: "2026-12-21T04:00:00Z",
    requeue_count: 0,
  };
  const session = {
    id: 1,
    title: "Practice",
    course_code: "CSC336",
    status: "active",
    slot_duration_mins: 10,
    lanes: [{ id: 2, lane_order: 1, ta_full_name: "Demo TA" }],
    slots: [slot],
  };
  const failures = installStrictMock(page, async (mock) => {
    const { path, expectMethod, send, missing } = mock;
    switch (path) {
      case "/auth/login":
        expectMethod("POST");
        return await send({ access_token: "mock" });
      case "/auth/me":
        expectMethod("GET");
        return await send({ id: 1, role: "student", full_name: "Demo" });
      case "/sessions":
        expectMethod("GET");
        return await send([]);
      case "/sessions/1":
        expectMethod("GET");
        return await missing();
      case "/sessions/1/me/slot":
        expectMethod("GET");
        return await send(slot);
      case "/sessions/1/me/evaluation":
        expectMethod("GET");
        return await send({
          id: 1,
          session_id: 1,
          slot_id: 3,
          raw_weighted_score: corrected ? 90 : 80,
          penalty_percent: 10,
          penalty_applied: true,
          final_score: corrected ? 81 : 72,
          finalized_at: new Date().toISOString(),
          criterion_scores: [
            {
              criterion_id: 4,
              title: "Code",
              max_score: 10,
              weight_percent: 100,
              display_order: 1,
              awarded_score: corrected ? 9 : 8,
            },
          ],
        });
      default:
        throw Error(
          `Unexpected mock request: ${mock.method} ${mock.url.pathname}`,
        );
    }
  });
  try {
    await signIn(page, origin, "student", demoPassword("student"));
    await openStudentSessionById(page, "1");
    await page.getByText("72 / 100", { exact: true }).waitFor();
    corrected = true;
    await clickText(page, "Refresh");
    await page.getByText("81 / 100", { exact: true }).waitFor();
    await page.getByText(/Weighted total 90/).waitFor();
    assert.deepEqual(failures, []);
    assert.deepEqual(errors, []);
    console.log("Simulated corrected result refresh passed");
  } finally {
    await page.close();
  }
}

async function simulatedDraftSurvivesQueuePollFailure(browser, origin) {
  const page = await browser.newPage();
  page.setDefaultTimeout(12000);
  const errors = trackPageErrors(page);
  let failQueue = false;
  let queueFailures = 0;
  let savedDraft = null;
  const slot = {
    id: 3,
    lane_id: 2,
    slot_number: 1,
    status: "in_progress",
    scheduled_start: "2026-12-21T04:00:00Z",
    requeue_count: 0,
    student_id: 1,
    student_full_name: "Demo Student",
    student_registration_number: "FA23-BCS-101",
  };
  const session = {
    id: 1,
    title: "Practice",
    course_code: "CSC336",
    status: "active",
    slot_duration_mins: 10,
    lanes: [
      {
        id: 2,
        lane_order: 1,
        ta_id: 2,
        ta_full_name: "Demo TA",
        breaks: [],
      },
    ],
    slots: [slot],
    rubric_criteria: [
      { id: 4, title: "Code", max_score: 10, weight_percent: 100 },
    ],
  };
  const queue = () => ({
    session_id: 1,
    lane_id: 2,
    lane_order: 1,
    ta_id: 2,
    ta_full_name: "Demo TA",
    session_status: "active",
    slot_duration_mins: 10,
    now: new Date().toISOString(),
    on_break: false,
    break_ends_at: null,
    break_status: null,
    pending_break_ends_at: null,
    in_progress_slot_id: 3,
    current_projected_end: "2026-12-21T04:10:00Z",
    next_unresolved_slot_id: null,
    slots: [{ ...slot }],
  });
  const failures = installStrictMock(page, async (mock) => {
    const { request, path, expectMethod, send, status, missing, method } = mock;
    switch (path) {
      case "/auth/login":
        expectMethod("POST");
        return await send({ access_token: "mock" });
      case "/auth/me":
        expectMethod("GET");
        return await send({ id: 2, role: "ta", full_name: "Demo TA" });
      case "/sessions":
        expectMethod("GET");
        return await send([session]);
      case "/sessions/1":
        expectMethod("GET");
        return await send(session);
      case "/sessions/1/lanes/2/queue":
        expectMethod("GET");
        if (failQueue) {
          queueFailures += 1;
          return await status(500, {
            error: {
              code: "server_error",
              message: "Temporary queue poll failure",
            },
          });
        }
        return await send(queue());
      case "/sessions/1/lanes/2/queue-events":
        expectMethod("GET");
        return await send([]);
      case "/sessions/1/submission-imports":
        expectMethod("GET");
        return await send([]);
      case "/sessions/1/slots/3/evaluation":
        if (method === "GET") return await missing();
        if (method === "PUT") {
          savedDraft = request.postDataJSON();
          return await send({
            id: 1,
            feedback_notes: savedDraft.feedback_notes ?? null,
            criterion_scores: savedDraft.criterion_scores,
          });
        }
        throw Error(`Unexpected mock method for ${path}: ${method}.`);
      default:
        throw Error(`Unexpected mock request: ${method} ${path}`);
    }
  });
  try {
    await signIn(page, origin, "ta", demoPassword("ta"));
    await page.locator(".card").click();
    await page.waitForURL("**/ta/1");
    await page.locator('[name="4"]').waitFor();
    await page.locator('[name="4"]').fill("7.5");
    await page
      .locator('[name="feedback_notes"]')
      .fill("Unsaved draft across poll failure");
    failQueue = true;
    await page.waitForResponse((r) => {
      const request = r.request();
      return (
        request.method() === "GET" &&
        new URL(request.url()).pathname ===
          "/api/v1/sessions/1/lanes/2/queue" &&
        r.status() === 500
      );
    });
    const alert = page
      .getByRole("alert")
      .filter({ hasText: "Temporary queue poll failure" });
    await alert.waitFor();
    await alert.getByRole("button", { name: "Retry", exact: true }).waitFor();
    await page
      .getByRole("button", { name: "Save draft", exact: true })
      .waitFor();
    assert.equal(await page.locator('[name="4"]').inputValue(), "7.5");
    assert.equal(
      await page.locator('[name="feedback_notes"]').inputValue(),
      "Unsaved draft across poll failure",
    );
    failQueue = false;
    const recovered = page.waitForResponse((r) => {
      const request = r.request();
      return (
        request.method() === "GET" &&
        new URL(request.url()).pathname ===
          "/api/v1/sessions/1/lanes/2/queue" &&
        r.ok()
      );
    });
    await alert.getByRole("button", { name: "Retry", exact: true }).click();
    await recovered;
    await alert.waitFor({ state: "detached" });
    assert.equal(await page.locator('[name="4"]').inputValue(), "7.5");
    assert.equal(
      await page.locator('[name="feedback_notes"]').inputValue(),
      "Unsaved draft across poll failure",
    );
    const draftResponse = page.waitForResponse((r) => {
      const request = r.request();
      return (
        request.method() === "PUT" &&
        new URL(request.url()).pathname ===
          "/api/v1/sessions/1/slots/3/evaluation"
      );
    });
    await page.getByRole("button", { name: "Save draft", exact: true }).click();
    assert.ok((await draftResponse).ok());
    await page.getByText("Draft saved.", { exact: true }).waitFor();
    assert.deepEqual(savedDraft, {
      criterion_scores: [{ criterion_id: 4, awarded_score: 7.5 }],
      feedback_notes: "Unsaved draft across poll failure",
    });
    assert.ok(queueFailures >= 1);
    assert.deepEqual(failures, []);
    assert.deepEqual(errors, []);
    console.log(
      "Simulated unsaved grading draft preserved across queue poll failure passed",
    );
  } finally {
    await page.close();
  }
}
