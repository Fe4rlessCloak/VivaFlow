const SAVED_SLOT_ID = /^[1-9]\d*$/;

function storage() {
  try {
    return globalThis.localStorage ?? null;
  } catch {
    return null;
  }
}

function sanitizeSavedSlots(value) {
  const saved = {};
  if (!value || typeof value !== "object" || Array.isArray(value)) return saved;
  for (const [id, title] of Object.entries(value)) {
    if (!SAVED_SLOT_ID.test(id) || typeof title !== "string") continue;
    saved[id] = title;
  }
  return saved;
}

export function readSavedSlots(key) {
  try {
    const stored = storage()?.getItem(key);
    if (!stored) return {};
    return sanitizeSavedSlots(JSON.parse(stored));
  } catch {
    return {};
  }
}

export function saveSlotShortcut(key, id, title) {
  const slotId = typeof id === "string" ? id : String(id ?? "");
  if (!SAVED_SLOT_ID.test(slotId)) return;
  const saved = readSavedSlots(key);
  if (title) saved[slotId] = typeof title === "string" ? title : String(title);
  else delete saved[slotId];
  try {
    storage()?.setItem(key, JSON.stringify(saved));
  } catch {
    // localStorage is an optional shortcut; the server stays authoritative.
  }
}
