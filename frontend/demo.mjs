import { readFileSync } from "node:fs";

// Reuse the public seed-demo table in the root README without copying passwords into the frontend.
const DEMO_ROLES = ["instructor", "ta", "student"];

function parseTableRow(line) {
  const trimmed = line.trim();
  if (!trimmed.includes("|")) return null;
  const cells = trimmed
    .split("|")
    .map((cell) => cell.replace(/`/g, "").trim());
  if (trimmed.startsWith("|")) cells.shift();
  if (trimmed.endsWith("|")) cells.pop();
  return cells.length > 0 ? cells : null;
}

function isSeparatorRow(cells) {
  return cells.every((cell) => /^:?-{3,}:?$/.test(cell));
}

export function parseDemoPasswords(markdown) {
  if (typeof markdown !== "string") {
    throw TypeError("README content must be a string.");
  }
  const lines = markdown.split(/\r?\n/);
  let table = null;
  for (let index = 0; index < lines.length; index += 1) {
    const headers = parseTableRow(lines[index]);
    if (!headers) continue;
    const names = headers.map((cell) => cell.toLowerCase());
    const roleIndex = names.indexOf("role");
    const emailIndex = names.indexOf("email");
    const passwordIndex = names.indexOf("password");
    if (roleIndex < 0 || emailIndex < 0 || passwordIndex < 0) continue;
    if (table) {
      throw Error(
        "Multiple demo account tables found in root README; expected one Role/Email/Password table.",
      );
    }
    const separator = parseTableRow(lines[index + 1] ?? "");
    if (!separator) {
      throw Error(
        "Malformed demo accounts table in root README: missing Markdown separator row.",
      );
    }
    if (
      separator.length !== headers.length ||
      !isSeparatorRow(separator)
    ) {
      throw Error(
        "Malformed demo accounts table in root README: invalid Markdown separator row.",
      );
    }
    const rows = [];
    let rowIndex = index + 2;
    while (rowIndex < lines.length) {
      const cells = parseTableRow(lines[rowIndex]);
      if (!cells) break;
      rows.push({ cells, lineNumber: rowIndex + 1 });
      rowIndex += 1;
    }
    if (rows.length === 0) {
      throw Error(
        "Malformed demo accounts table in root README: no account rows found.",
      );
    }
    table = {
      headerCount: headers.length,
      roleIndex,
      emailIndex,
      passwordIndex,
      rows,
    };
    index = rowIndex - 1;
  }
  if (!table) {
    throw Error(
      "Missing demo accounts table in root README (expected Role, Email and Password columns).",
    );
  }
  const passwords = {};
  for (const { cells, lineNumber } of table.rows) {
    if (cells.length !== table.headerCount) {
      throw Error(
        `Malformed demo account row on root README line ${lineNumber}: expected ${table.headerCount} columns, found ${cells.length}.`,
      );
    }
    const role = cells[table.roleIndex].trim().toLowerCase();
    const email = cells[table.emailIndex].trim().toLowerCase();
    const password = cells[table.passwordIndex];
    if (!DEMO_ROLES.includes(role)) continue;
    if (!email) {
      throw Error(
        `Malformed demo account row for role "${role}" on root README line ${lineNumber}: missing email.`,
      );
    }
    if (!password) {
      throw Error(
        `Malformed demo account row for role "${role}" on root README line ${lineNumber}: missing password.`,
      );
    }
    // Summary rows such as "student2@… … student25@…" are not the primary demo account.
    if (email !== `${role}@vivaflow.dev`) continue;
    if (Object.hasOwn(passwords, role)) {
      throw Error(
        `Duplicate demo account row for role "${role}" in root README demo accounts table.`,
      );
    }
    if (/\s/.test(password) || /…|\.\.\./.test(password)) {
      throw Error(
        `Malformed password for demo role "${role}" on root README line ${lineNumber}.`,
      );
    }
    passwords[role] = password;
  }
  for (const role of DEMO_ROLES) {
    if (!Object.hasOwn(passwords, role)) {
      throw Error(
        `Missing demo account row for role "${role}" (${role}@vivaflow.dev) in root README demo accounts table.`,
      );
    }
  }
  return passwords;
}

const passwords = parseDemoPasswords(
  readFileSync(new URL("../README.md", import.meta.url), "utf8"),
);

export function demoPassword(role) {
  const normalized = String(role).trim().toLowerCase();
  if (!Object.hasOwn(passwords, normalized)) {
    throw Error(
      `Unknown demo role "${role}". Expected one of: ${DEMO_ROLES.join(", ")}.`,
    );
  }
  return passwords[normalized];
}
