const MINUTE_MS = 60 * 1000;

function toTimestamp(value) {
  if (value === null || value === undefined || value === "") return null;
  const time = value instanceof Date ? value.getTime() : Date.parse(value);
  return Number.isNaN(time) ? null : time;
}

function criterionBaseline(record, criterionId) {
  const row = record?.criterion_scores?.find(
    (item) => Number(item.criterion_id) === Number(criterionId),
  );
  if (row === undefined) return undefined;
  return row.awarded_score;
}

function parseScore(value) {
  if (value === null || value === undefined) return null;
  const text = typeof value === "string" ? value.trim() : value;
  if (text === "") return null;
  const number = Number(text);
  return Number.isFinite(number) ? number : NaN;
}

function roundToHundredths(value) {
  if (typeof value === "number") {
    if (!Number.isFinite(value)) return null;
  } else if (typeof value !== "string") {
    return null;
  }
  const text = (typeof value === "string" ? value : String(value)).trim();
  if (text === "") return null;
  const match =
    /^([+-]?)(?:(\d+)(?:\.(\d*))?|\.(\d+))(?:[eE]([+-]?\d+))?$/.exec(text);
  if (!match) return null;
  const negative = match[1] === "-";
  const integer = match[2] ?? "0";
  const fraction = match[3] ?? match[4] ?? "";
  const exponent = match[5] ? Number(match[5]) : 0;
  if (!Number.isSafeInteger(exponent)) return null;
  const digits = BigInt(integer + fraction);
  const shift = exponent - fraction.length + 2;
  let cents;
  if (shift >= 0) {
    cents = digits * 10n ** BigInt(shift);
  } else {
    const divisor = 10n ** BigInt(-shift);
    cents = digits / divisor;
    if ((digits % divisor) * 2n >= divisor) cents += 1n;
  }
  return negative && cents !== 0n ? -cents : cents;
}

function sameRoundedValue(left, right) {
  const roundedLeft = roundToHundredths(left);
  const roundedRight = roundToHundredths(right);
  return (
    roundedLeft !== null &&
    roundedRight !== null &&
    roundedLeft === roundedRight
  );
}

export function fieldsFromRecord(record, criteria = []) {
  const fields = {
    feedback_notes: record?.feedback_notes ?? "",
    penalty_percent: "",
    reason: "",
  };
  for (const criterion of criteria) {
    const baseline = criterionBaseline(record, criterion.id);
    fields[String(criterion.id)] =
      baseline === undefined || baseline === null ? "" : String(baseline);
  }
  return fields;
}

export function buildDraftPayload(fields = {}, record = null, criteria = []) {
  const criterion_scores = [];
  for (const criterion of criteria) {
    const value = parseScore(fields[String(criterion.id)]);
    if (value === null) {
      const baseline = criterionBaseline(record, criterion.id);
      if (baseline !== undefined && baseline !== null) {
        throw Error(
          `"${criterion.title}" already has a saved score of ${baseline}. ` +
            "Blank values cannot remove a saved score.",
        );
      }
      continue;
    }
    if (Number.isNaN(value)) {
      throw Error(`Enter a valid numeric score for "${criterion.title}".`);
    }
    criterion_scores.push({
      criterion_id: criterion.id,
      awarded_score: value,
    });
  }
  return {
    criterion_scores,
    feedback_notes: fields.feedback_notes ?? "",
  };
}

export function buildCompletionPayload(fields = {}, criteria = []) {
  const criterion_scores = [];
  for (const criterion of criteria) {
    const value = parseScore(fields[String(criterion.id)]);
    if (value === null) throw Error("Score every criterion first.");
    if (Number.isNaN(value)) {
      throw Error(`Enter a valid numeric score for "${criterion.title}".`);
    }
    criterion_scores.push({
      criterion_id: criterion.id,
      awarded_score: value,
    });
  }
  return {
    criterion_scores,
    feedback_notes: fields.feedback_notes ?? "",
  };
}

export function buildCorrectionPayload(
  fields = {},
  record = null,
  criteria = [],
) {
  const criterion_scores = [];
  for (const criterion of criteria) {
    const value = parseScore(fields[String(criterion.id)]);
    const baseline = criterionBaseline(record, criterion.id);
    if (value === null) {
      if (baseline !== undefined && baseline !== null) {
        throw Error(
          `"${criterion.title}" already has a saved score of ${baseline}. ` +
            "Blank values cannot remove a saved score.",
        );
      }
      continue;
    }
    if (Number.isNaN(value)) {
      throw Error(`Enter a valid numeric score for "${criterion.title}".`);
    }
    const maximum = Number(criterion.max_score);
    if (
      value < 0 ||
      (Number.isFinite(maximum) && value > maximum)
    ) {
      throw Error(
        `Score for "${criterion.title}" must be between 0 and ${criterion.max_score}.`,
      );
    }
    if (
      baseline === undefined ||
      baseline === null ||
      !sameRoundedValue(value, baseline)
    ) {
      criterion_scores.push({
        criterion_id: criterion.id,
        awarded_score: value,
      });
    }
  }

  const body = { reason: String(fields.reason ?? "").trim() };

  const feedback = fields.feedback_notes ?? "";
  const baselineFeedback = record?.feedback_notes ?? "";
  if (feedback !== baselineFeedback) {
    body.feedback_notes = feedback === "" ? null : feedback;
  }

  const penalty = parseScore(fields.penalty_percent);
  if (penalty !== null) {
    if (Number.isNaN(penalty) || penalty < 0 || penalty > 100) {
      throw Error("Penalty must be a number between 0 and 100.");
    }
    const baselinePenalty = record?.penalty_percent;
    if (
      baselinePenalty === undefined ||
      baselinePenalty === null ||
      !sameRoundedValue(penalty, baselinePenalty)
    ) {
      body.penalty_percent = penalty;
    }
  }

  if (criterion_scores.length > 0) body.criterion_scores = criterion_scores;

  if (
    !("criterion_scores" in body) &&
    !("feedback_notes" in body) &&
    !("penalty_percent" in body)
  ) {
    throw Error(
      "No changes to save. Change a score, feedback note, or penalty before correcting the evaluation.",
    );
  }
  if (!body.reason) throw Error("Enter a reason for the correction.");
  return body;
}

/**
 * Scheduled Break intervals for a Lane, mirroring backend
 * `scheduled_break_intervals`. Returns `{ startsAt, endsAt }` Date pairs.
 */
export function scheduledBreakIntervals({
  breaks = [],
  slots = [],
  slotDurationMins,
} = {}) {
  const durationMins = Number(slotDurationMins);
  const slotsByNumber = new Map(
    slots
      .filter((slot) => slot && slot.slot_number !== undefined)
      .map((slot) => [slot.slot_number, slot]),
  );
  const intervals = [];
  for (const laneBreak of breaks) {
    if (!laneBreak || laneBreak.break_type !== "scheduled") continue;
    const startsAt = toTimestamp(laneBreak.starts_at);
    const endsAt = toTimestamp(laneBreak.ends_at);
    if (startsAt !== null && endsAt !== null) {
      intervals.push({
        startsAt: new Date(startsAt),
        endsAt: new Date(endsAt),
      });
      continue;
    }
    if (
      laneBreak.after_slot_number !== null &&
      laneBreak.after_slot_number !== undefined &&
      laneBreak.duration_mins !== null &&
      laneBreak.duration_mins !== undefined
    ) {
      const afterSlot = slotsByNumber.get(laneBreak.after_slot_number);
      const slotStart = afterSlot
        ? toTimestamp(afterSlot.scheduled_start)
        : null;
      if (slotStart === null || !Number.isFinite(durationMins)) continue;
      const start = slotStart + durationMins * MINUTE_MS;
      const end = start + Number(laneBreak.duration_mins) * MINUTE_MS;
      intervals.push({
        startsAt: new Date(start),
        endsAt: new Date(end),
      });
    }
  }
  return intervals;
}

/**
 * Returns the latest end Date of any scheduled Break active at `now`
 * (`startsAt <= now < endsAt`), or null when none is active.
 */
export function getActiveScheduledBreakEnd({
  breaks = [],
  slots = [],
  slotDurationMins,
  now,
} = {}) {
  const nowTime = toTimestamp(now);
  if (nowTime === null) return null;
  const activeEnds = scheduledBreakIntervals({
    breaks,
    slots,
    slotDurationMins,
  })
    .filter(
      ({ startsAt, endsAt }) =>
        startsAt.getTime() <= nowTime && nowTime < endsAt.getTime(),
    )
    .map(({ endsAt }) => endsAt.getTime());
  return activeEnds.length > 0 ? new Date(Math.max(...activeEnds)) : null;
}
