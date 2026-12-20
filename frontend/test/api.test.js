import test from "node:test";
import assert from "node:assert/strict";
import { api, optional } from "../src/api.js";
global.sessionStorage = { getItem: () => "test" };
test("prefix, bearer token, JSON and empty success", async () => {
  global.fetch = async (url, init) => {
    assert.equal(url, "/api/v1/sessions/4/slots/2/book");
    assert.equal(init.headers.Authorization, "Bearer test");
    assert.equal(init.method, "POST");
    assert.equal(init.body, undefined);
    return new Response(null, { status: 204 });
  };
  assert.equal(await api("/sessions/4/slots/2/book", "POST"), null);
});
test("only 404 is optional", async () => {
  global.fetch = async () =>
    Response.json({ error: { message: "Unavailable" } }, { status: 404 });
  assert.equal(await api("/sessions/1/me/slot").catch(optional), null);
  global.fetch = async () =>
    Response.json({ error: { message: "Forbidden" } }, { status: 403 });
  await assert.rejects(api("/sessions").catch(optional), /Forbidden/);
});
test("expired token triggers sign out", async () => {
  let expired = false;
  global.window = { dispatchEvent: (e) => (expired = e.type === "expired") };
  global.fetch = async () =>
    Response.json({ error: { message: "Expired" } }, { status: 401 });
  await assert.rejects(api("/auth/me"), /Expired/);
  assert.ok(expired);
});
test("validation error details propagate to the thrown error", async () => {
  const details = [{ msg: "Field required" }, { msg: "Score out of range" }];
  global.fetch = async () =>
    Response.json(
      {
        error: {
          code: "validation_error",
          message: "Invalid request",
          details,
        },
      },
      { status: 422 },
    );
  await assert.rejects(api("/sessions", "POST", {}), (error) => {
    assert.equal(error.message, "Field required Score out of range");
    assert.equal(error.status, 422);
    assert.equal(error.code, "validation_error");
    assert.deepEqual(error.details, details);
    return true;
  });
});
test("object error details and fallback message are preserved", async () => {
  const details = { break_ends_at: "2026-12-21T10:15:00Z" };
  global.fetch = async () =>
    Response.json(
      {
        error: {
          code: "lane_on_break",
          message: "Lane is on a Break.",
          details,
        },
      },
      { status: 409 },
    );
  await assert.rejects(api("/sessions/1/slots/1/start", "POST"), (error) => {
    assert.equal(error.message, "Lane is on a Break.");
    assert.equal(error.status, 409);
    assert.equal(error.code, "lane_on_break");
    assert.deepEqual(error.details, details);
    return true;
  });
  global.fetch = async () => new Response("", { status: 502 });
  await assert.rejects(api("/sessions"), (error) => {
    assert.equal(
      error.message,
      "Cannot reach VivaFlow. Check the API on port 8000.",
    );
    assert.equal(error.status, 502);
    assert.equal(error.code, undefined);
    return true;
  });
});
