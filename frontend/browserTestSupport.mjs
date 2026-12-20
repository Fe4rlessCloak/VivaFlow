import { chromium } from "playwright-core";
import { createServer } from "vite";

export async function startVite(port) {
  const server = await createServer({
    server: { port, host: "127.0.0.1", strictPort: true },
  });
  await server.listen();
  return { server, origin: `http://127.0.0.1:${port}` };
}

export async function launchBrowser({ headless = true } = {}) {
  return chromium.launch({
    channel: process.env.BROWSER_CHANNEL || "msedge",
    headless,
  });
}

export function demoEmail(role) {
  return role + "@vivaflow.dev";
}

export function clickText(page, text) {
  return page.getByText(text, { exact: true }).first().click();
}

export function waitForText(page, text) {
  return page.getByText(text, { exact: true }).first().waitFor();
}

export function trackPageErrors(page, errors = []) {
  page.on("pageerror", (error) => errors.push(error.message));
  return errors;
}

export async function submitLogin(page, role, password) {
  await page.fill("[name=email]", demoEmail(role));
  await page.fill("[name=password]", password);
  await clickText(page, "Sign in →");
  await page.waitForURL("**/" + role);
}

export async function signIn(page, origin, role, password) {
  await page.goto(origin + "/login");
  await submitLogin(page, role, password);
}
