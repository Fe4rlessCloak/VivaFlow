import test from "node:test";
import assert from "node:assert/strict";
import { demoPassword, parseDemoPasswords } from "../demo.mjs";

test("root README demo passwords are parsed for all three roles", () => {
  assert.equal(demoPassword("instructor"), "instructor123");
  assert.equal(demoPassword("ta"), "ta123456");
  assert.equal(demoPassword("student"), "student123");
  assert.equal(demoPassword(" STUDENT "), "student123");
  assert.throws(() => demoPassword("admin"), /Unknown demo role "admin"/);
});

test("parser tolerates whitespace, missing/extra backticks and reordered columns", () => {
  const markdown = [
    "# Demo",
    "",
    "| Password | Role | Name | Email | Registration number |",
    "| :---: | --- | --- | :--- | --- |",
    "|   inst-pass   | instructor | Demo | instructor@vivaflow.dev | STAFF-INS-001 |",
    "| ``ta-pass`` | ta | Demo TA | `ta@vivaflow.dev` | STAFF-TA-001 |",
    "| student-pass | student | Demo Student | `student@vivaflow.dev` | FA23-BCS-101 |",
    "| `student-pass` | student | Demo Student 02 … 25 | `student2@vivaflow.dev` … `student25@vivaflow.dev` | FA23-BCS-102 … 125 |",
  ].join("\n");
  assert.deepEqual(parseDemoPasswords(markdown), {
    instructor: "inst-pass",
    ta: "ta-pass",
    student: "student-pass",
  });
});

test("parser accepts tables without outer pipes", () => {
  const markdown = [
    "Role | Email | Password",
    "--- | --- | ---",
    "instructor | instructor@vivaflow.dev | inst",
    "ta | ta@vivaflow.dev | ta-pass",
    "student | student@vivaflow.dev | stu-pass",
  ].join("\n");
  assert.deepEqual(parseDemoPasswords(markdown), {
    instructor: "inst",
    ta: "ta-pass",
    student: "stu-pass",
  });
});

test("parser throws clear errors for missing or malformed tables", () => {
  assert.throws(
    () => parseDemoPasswords("No accounts here."),
    /Missing demo accounts table in root README/,
  );
  assert.throws(
    () =>
      parseDemoPasswords(
        "| Role | Email | Password |\n\n| instructor | instructor@vivaflow.dev | inst |",
      ),
    /missing Markdown separator row/,
  );
  assert.throws(
    () =>
      parseDemoPasswords(
        "| Role | Email | Password |\n| not a separator |\n| instructor | instructor@vivaflow.dev | inst |",
      ),
    /invalid Markdown separator row/,
  );
  assert.throws(
    () =>
      parseDemoPasswords(
        [
          "| Role | Email | Password |",
          "| --- | --- | --- |",
          "| instructor | instructor@vivaflow.dev |",
        ].join("\n"),
      ),
    /Malformed demo account row on root README line 3/,
  );
  assert.throws(
    () => parseDemoPasswords(null),
    /README content must be a string/,
  );
});

test("parser validates required roles, passwords and duplicates", () => {
  const base = [
    "| Role | Email | Password |",
    "| --- | --- | --- |",
  ];
  assert.throws(
    () =>
      parseDemoPasswords(
        [
          ...base,
          "| instructor | instructor@vivaflow.dev | inst |",
          "| ta | ta@vivaflow.dev | ta-pass |",
        ].join("\n"),
      ),
    /Missing demo account row for role "student"/,
  );
  assert.throws(
    () =>
      parseDemoPasswords(
        [
          "| Role | Email | Password |",
          "| --- | --- | --- |",
          "| instructor | instructor@vivaflow.dev | inst |",
          "| ta | ta@vivaflow.dev | ta-pass |",
          "| student | student@vivaflow.dev | |",
        ].join("\n"),
      ),
    /Malformed demo account row for role "student".*missing password/,
  );
  assert.throws(
    () =>
      parseDemoPasswords(
        [
          "| Role | Email | Password |",
          "| --- | --- | --- |",
          "| instructor | instructor@vivaflow.dev | inst |",
          "| ta | ta@vivaflow.dev | ta-pass |",
          "| student | student@vivaflow.dev | stu-pass |",
          "| student | student@vivaflow.dev | stu-pass |",
        ].join("\n"),
      ),
    /Duplicate demo account row for role "student"/,
  );
  assert.throws(
    () =>
      parseDemoPasswords(
        [
          "| Role | Email | Password |",
          "| --- | --- | --- |",
          "| instructor | instructor@vivaflow.dev | inst |",
          "| ta | ta@vivaflow.dev | ta pass |",
          "| student | student@vivaflow.dev | stu-pass |",
        ].join("\n"),
      ),
    /Malformed password for demo role "ta"/,
  );
});
