import { readFileSync } from "node:fs";

// Reuse the public seed-demo table without copying passwords into the frontend.
const rows = readFileSync(
  new URL("../README.md", import.meta.url),
  "utf8",
).split("\n");
export function demoPassword(role) {
  const row = rows.find(
    (line) =>
      line.startsWith("| " + role + " |") &&
      line.includes(" " + String.fromCharCode(96) + role + "@vivaflow.dev"),
  );
  if (!row) throw Error("Missing demo account in backend README");
  return row.split("|")[4].trim().slice(1, -1);
}
