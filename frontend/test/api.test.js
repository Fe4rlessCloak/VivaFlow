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
