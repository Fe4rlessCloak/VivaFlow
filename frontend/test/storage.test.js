import test from "node:test";
import assert from "node:assert/strict";
import { readSavedSlots, saveSlotShortcut } from "../src/storage.js";

function withStorage(t, value) {
  const descriptor = Object.getOwnPropertyDescriptor(
    globalThis,
    "localStorage",
  );
  if (typeof value === "function") {
    Object.defineProperty(globalThis, "localStorage", {
      configurable: true,
      get: value,
    });
  } else {
    Object.defineProperty(globalThis, "localStorage", {
      configurable: true,
      writable: true,
      value,
    });
  }
  t.after(() => {
    if (descriptor)
      Object.defineProperty(globalThis, "localStorage", descriptor);
    else delete globalThis.localStorage;
  });
}

function memoryStorage(initial = {}) {
  const map = new Map(Object.entries(initial));
  return {
    map,
    getItem: (key) => (map.has(key) ? map.get(key) : null),
    setItem: (key, value) => map.set(key, String(value)),
    removeItem: (key) => map.delete(key),
  };
}

test("readSavedSlots keeps valid entries and drops malformed ones", (t) => {
  const store = memoryStorage({
    "vf.slots.1": JSON.stringify({
      12: "Lab",
      3: "Viva",
      0: "Zero",
      "-4": "Negative",
      "01": "Leading zero",
      "1.5": "Fraction",
      abc: "Text id",
      13: { title: "Lab" },
      14: 42,
      15: null,
      16: ["Lab"],
    }),
  });
  withStorage(t, store);
  assert.deepEqual(readSavedSlots("vf.slots.1"), {
    12: "Lab",
    3: "Viva",
  });
});

test("readSavedSlots drops malformed JSON, primitives, arrays and nested shapes", (t) => {
  const store = memoryStorage();
  withStorage(t, store);
  for (const [label, raw] of [
    ["invalid JSON", "{bad"],
    ["array", '["Lab"]'],
    ["string primitive", '"Lab"'],
    ["number primitive", "42"],
    ["boolean primitive", "true"],
    ["null primitive", "null"],
    ["empty string", ""],
  ]) {
    store.setItem("vf.slots.1", raw);
    assert.deepEqual(readSavedSlots("vf.slots.1"), {}, label);
  }
  store.setItem("vf.slots.1", JSON.stringify({ 12: { title: "Lab" } }));
  assert.deepEqual(readSavedSlots("vf.slots.1"), {});
  assert.deepEqual(readSavedSlots("missing"), {});
});

test("readSavedSlots and saveSlotShortcut tolerate storage exceptions", (t) => {
  withStorage(t, () => {
    throw new Error("blocked");
  });
  assert.deepEqual(readSavedSlots("vf.slots.1"), {});
  assert.doesNotThrow(() => saveSlotShortcut("vf.slots.1", 12, "Lab"));

  withStorage(t, {
    getItem() {
      throw new Error("denied");
    },
    setItem() {},
  });
  assert.deepEqual(readSavedSlots("vf.slots.1"), {});
  assert.doesNotThrow(() => saveSlotShortcut("vf.slots.1", 12, "Lab"));

  withStorage(t, {
    getItem: () => null,
    setItem() {
      throw new Error("quota");
    },
  });
  assert.doesNotThrow(() => saveSlotShortcut("vf.slots.1", 12, "Lab"));
});

test("saveSlotShortcut sets, updates, deletes and rejects invalid IDs", (t) => {
  const store = memoryStorage();
  withStorage(t, store);
  saveSlotShortcut("vf.slots.1", 12, "Lab");
  assert.equal(store.getItem("vf.slots.1"), JSON.stringify({ 12: "Lab" }));
  saveSlotShortcut("vf.slots.1", "3", "Viva");
  assert.deepEqual(readSavedSlots("vf.slots.1"), { 12: "Lab", 3: "Viva" });
  saveSlotShortcut("vf.slots.1", 12, "Updated Lab");
  assert.deepEqual(readSavedSlots("vf.slots.1"), {
    12: "Updated Lab",
    3: "Viva",
  });
  saveSlotShortcut("vf.slots.1", 12, null);
  assert.deepEqual(readSavedSlots("vf.slots.1"), { 3: "Viva" });
  saveSlotShortcut("vf.slots.1", 3, "");
  assert.deepEqual(readSavedSlots("vf.slots.1"), {});

  saveSlotShortcut("vf.slots.1", 7, "Keep");
  for (const bad of [
    "0",
    "-2",
    "abc",
    "01",
    "1.5",
    0,
    -1,
    1.5,
    null,
    undefined,
  ]) {
    assert.doesNotThrow(() => saveSlotShortcut("vf.slots.1", bad, "Bad"));
  }
  assert.deepEqual(readSavedSlots("vf.slots.1"), { 7: "Keep" });

  store.setItem("vf.slots.1", JSON.stringify({ 12: { title: "Lab" } }));
  saveSlotShortcut("vf.slots.1", 12, "Lab");
  assert.deepEqual(readSavedSlots("vf.slots.1"), { 12: "Lab" });
});
