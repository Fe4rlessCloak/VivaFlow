import test from "node:test";
import assert from "node:assert/strict";
import {
  buildCompletionPayload,
  buildCorrectionPayload,
  buildDraftPayload,
  fieldsFromRecord,
  getActiveScheduledBreakEnd,
  scheduledBreakIntervals,
} from "../src/queueLogic.js";

const criteria = [
  { id: 4, title: "Code", max_score: 10, weight_percent: 60 },
  { id: 5, title: "Viva", max_score: 10, weight_percent: 40 },
];

const saved = {
  feedback_notes: "Old feedback",
  penalty_percent: 0,
  criterion_scores: [
    { criterion_id: 4, awarded_score: 8 },
    { criterion_id: 5, awarded_score: 7 },
  ],
};

test("fieldsFromRecord maps saved scores and blanks unsaved criteria", () => {
  assert.deepEqual(fieldsFromRecord(null, criteria), {
    feedback_notes: "",
    penalty_percent: "",
    reason: "",
    4: "",
    5: "",
  });
  const partial = {
    feedback_notes: "Draft note",
    criterion_scores: [{ criterion_id: 4, awarded_score: 8 }],
  };
  assert.deepEqual(fieldsFromRecord(partial, criteria), {
    feedback_notes: "Draft note",
    penalty_percent: "",
    reason: "",
    4: "8",
    5: "",
  });
});

test("buildDraftPayload allows partial drafts when no saved score is being cleared", () => {
  assert.deepEqual(
    buildDraftPayload(
      { 4: " 8.5 ", 5: "", feedback_notes: "Keep going" },
      null,
      criteria,
    ),
    {
      criterion_scores: [{ criterion_id: 4, awarded_score: 8.5 }],
      feedback_notes: "Keep going",
    },
  );
  assert.deepEqual(buildDraftPayload({}, null, criteria), {
    criterion_scores: [],
    feedback_notes: "",
  });
  assert.deepEqual(
    buildDraftPayload(
      { 4: "9", 5: "7", feedback_notes: "Updated" },
      saved,
      criteria,
    ),
    {
      criterion_scores: [
        { criterion_id: 4, awarded_score: 9 },
        { criterion_id: 5, awarded_score: 7 },
      ],
      feedback_notes: "Updated",
    },
  );
});

test("buildDraftPayload rejects clearing a saved mark or invalid numbers", () => {
  assert.throws(
    () =>
      buildDraftPayload(
        { 4: "", 5: "7", feedback_notes: "Note" },
        saved,
        criteria,
      ),
    /"Code" already has a saved score of 8\. Blank values cannot remove a saved score\./,
  );
  assert.throws(
    () => buildDraftPayload({ 4: "8", 5: "   " }, saved, criteria),
    /"Viva" already has a saved score of 7/,
  );
  assert.throws(
    () => buildDraftPayload({ 4: "abc" }, null, criteria),
    /Enter a valid numeric score for "Code"\./,
  );
  assert.throws(
    () => buildDraftPayload({ 4: "Infinity" }, null, criteria),
    /Enter a valid numeric score for "Code"\./,
  );
});

test("buildCompletionPayload requires every criterion", () => {
  assert.deepEqual(
    buildCompletionPayload(
      { 4: "0", 5: "10", feedback_notes: "Final" },
      criteria,
    ),
    {
      criterion_scores: [
        { criterion_id: 4, awarded_score: 0 },
        { criterion_id: 5, awarded_score: 10 },
      ],
      feedback_notes: "Final",
    },
  );
  assert.throws(
    () => buildCompletionPayload({ 4: "8", 5: "" }, criteria),
    /Score every criterion first\./,
  );
  assert.throws(
    () => buildCompletionPayload({ 4: "8" }, criteria),
    /Score every criterion first\./,
  );
  assert.throws(
    () => buildCompletionPayload({ 4: "8", 5: "bad" }, criteria),
    /Enter a valid numeric score for "Viva"\./,
  );
});

test("buildCorrectionPayload sends only changed fields (H1 partial payload)", () => {
  const fields = fieldsFromRecord(saved, criteria);
  fields.reason = "  Fix score  ";
  fields[5] = "9";
  assert.deepEqual(buildCorrectionPayload(fields, saved, criteria), {
    reason: "Fix score",
    criterion_scores: [{ criterion_id: 5, awarded_score: 9 }],
  });
  const sameScore = fieldsFromRecord(saved, criteria);
  sameScore.reason = "No numeric change";
  sameScore[4] = "8.0";
  assert.throws(
    () => buildCorrectionPayload(sameScore, saved, criteria),
    /No changes to save/,
  );
});

test("buildCorrectionPayload rejects no-ops, missing reason and clearing saved marks", () => {
  const unchanged = fieldsFromRecord(saved, criteria);
  unchanged.reason = "Only a reason";
  assert.throws(
    () => buildCorrectionPayload(unchanged, saved, criteria),
    /No changes to save\. Change a score, feedback note, or penalty before correcting the evaluation\./,
  );
  assert.throws(
    () => buildCorrectionPayload({ ...unchanged, 4: "9", reason: "   " }, saved, criteria),
    /Enter a reason for the correction\./,
  );
  assert.throws(
    () => buildCorrectionPayload({ ...unchanged, 4: "", reason: "Try clear" }, saved, criteria),
    /"Code" already has a saved score of 8\. Blank values cannot remove a saved score\./,
  );
  assert.throws(
    () => buildCorrectionPayload({ ...unchanged, 4: "bad", reason: "Fix" }, saved, criteria),
    /Enter a valid numeric score for "Code"\./,
  );
});

test("buildCorrectionPayload handles feedback changes and clearing", () => {
  const fields = fieldsFromRecord(saved, criteria);
  fields.reason = "Clear feedback";
  fields.feedback_notes = "";
  assert.deepEqual(buildCorrectionPayload(fields, saved, criteria), {
    reason: "Clear feedback",
    feedback_notes: null,
  });
  const updated = fieldsFromRecord(saved, criteria);
  updated.reason = "Update feedback";
  updated.feedback_notes = "Reviewed";
  assert.deepEqual(buildCorrectionPayload(updated, saved, criteria), {
    reason: "Update feedback",
    feedback_notes: "Reviewed",
  });
  const emptySaved = { feedback_notes: "", criterion_scores: saved.criterion_scores };
  const unchangedFeedback = fieldsFromRecord(emptySaved, criteria);
  unchangedFeedback.reason = "Change score only";
  unchangedFeedback[4] = "9";
  assert.deepEqual(
    buildCorrectionPayload(unchangedFeedback, emptySaved, criteria),
    {
      reason: "Change score only",
      criterion_scores: [{ criterion_id: 4, awarded_score: 9 }],
    },
  );
});

test("buildCorrectionPayload rejects raw out-of-range scores even alongside other changes", () => {
  const fields = fieldsFromRecord(
    { ...saved, penalty_percent: 0 },
    criteria,
  );
  fields.reason = "Range check";
  fields.feedback_notes = "Changed feedback";
  fields[4] = "10.001";
  assert.throws(
    () =>
      buildCorrectionPayload(
        fields,
        { ...saved, penalty_percent: 0 },
        criteria,
      ),
    /Score for "Code" must be between 0 and 10\./,
  );
  const zeroSaved = {
    ...saved,
    penalty_percent: 0,
    criterion_scores: [
      { criterion_id: 4, awarded_score: 0 },
      { criterion_id: 5, awarded_score: 7 },
    ],
  };
  const negative = fieldsFromRecord(zeroSaved, criteria);
  negative.reason = "Negative score";
  negative.feedback_notes = "Changed feedback";
  negative[4] = "-0.001";
  assert.throws(
    () => buildCorrectionPayload(negative, zeroSaved, criteria),
    /Score for "Code" must be between 0 and 10\./,
  );
});

test("buildCorrectionPayload validates penalty overrides", () => {
  const base = fieldsFromRecord(saved, criteria);
  base.reason = "Penalty override";
  assert.deepEqual(
    buildCorrectionPayload({ ...base, penalty_percent: "15" }, saved, criteria),
    { reason: "Penalty override", penalty_percent: 15 },
  );
  const penalized = { ...saved, penalty_percent: 10 };
  const clearBase = fieldsFromRecord(penalized, criteria);
  clearBase.reason = "Penalty override";
  assert.deepEqual(
    buildCorrectionPayload(
      { ...clearBase, penalty_percent: "0" },
      penalized,
      criteria,
    ),
    { reason: "Penalty override", penalty_percent: 0 },
  );
  for (const bad of [
    "-1",
    "101",
    "abc",
    "Infinity",
    "-0.001",
    "100.004",
    "1e309",
  ]) {
    assert.throws(
      () =>
        buildCorrectionPayload(
          { ...base, penalty_percent: bad },
          saved,
          criteria,
        ),
      /Penalty must be a number between 0 and 100\./,
    );
  }
});

test("buildCorrectionPayload omits unchanged penalties and rounded no-op scores", () => {
  const noOp = fieldsFromRecord(saved, criteria);
  noOp.reason = "Rounded no-op";
  noOp[4] = "8.001";
  noOp.penalty_percent = "0";
  assert.throws(
    () => buildCorrectionPayload(noOp, saved, criteria),
    /No changes to save\. Change a score, feedback note, or penalty before correcting the evaluation\./,
  );

  const mixed = fieldsFromRecord(saved, criteria);
  mixed.reason = "Real change beside rounded no-op";
  mixed[4] = "8.001";
  mixed[5] = "9";
  mixed.feedback_notes = "Updated feedback";
  mixed.penalty_percent = "15";
  assert.deepEqual(buildCorrectionPayload(mixed, saved, criteria), {
    reason: "Real change beside rounded no-op",
    feedback_notes: "Updated feedback",
    penalty_percent: 15,
    criterion_scores: [{ criterion_id: 5, awarded_score: 9 }],
  });

  const unchangedPenalty = { ...saved, penalty_percent: 10 };
  const samePenalty = fieldsFromRecord(unchangedPenalty, criteria);
  samePenalty.reason = "Same penalty";
  samePenalty.penalty_percent = "10";
  assert.throws(
    () => buildCorrectionPayload(samePenalty, unchangedPenalty, criteria),
    /No changes to save/,
  );
  const roundedPenalty = fieldsFromRecord(unchangedPenalty, criteria);
  roundedPenalty.reason = "Rounded same penalty";
  roundedPenalty.penalty_percent = "10.001";
  assert.throws(
    () => buildCorrectionPayload(roundedPenalty, unchangedPenalty, criteria),
    /No changes to save/,
  );
});

test("buildCorrectionPayload mirrors backend half-up two-decimal rounding boundaries", () => {
  const boundaryCase = (baseline, input) => {
    const record = {
      feedback_notes: "",
      penalty_percent: 0,
      criterion_scores: [{ criterion_id: 4, awarded_score: baseline }],
    };
    const fields = fieldsFromRecord(record, [criteria[0]]);
    fields.reason = "Boundary";
    fields[4] = input;
    return buildCorrectionPayload(fields, record, [criteria[0]]);
  };
  assert.throws(() => boundaryCase(1.01, "1.005"), /No changes to save/);
  assert.deepEqual(boundaryCase(1, "1.005"), {
    reason: "Boundary",
    criterion_scores: [{ criterion_id: 4, awarded_score: 1.005 }],
  });
  assert.throws(() => boundaryCase(8.01, "8.006"), /No changes to save/);
  assert.deepEqual(boundaryCase(8, "8.006"), {
    reason: "Boundary",
    criterion_scores: [{ criterion_id: 4, awarded_score: 8.006 }],
  });
  assert.throws(() => boundaryCase(8, "7.999"), /No changes to save/);
  assert.deepEqual(boundaryCase(8, "8.005"), {
    reason: "Boundary",
    criterion_scores: [{ criterion_id: 4, awarded_score: 8.005 }],
  });
  assert.throws(() => boundaryCase(1, "1.004"), /No changes to save/);
  assert.deepEqual(boundaryCase(1, "1.006"), {
    reason: "Boundary",
    criterion_scores: [{ criterion_id: 4, awarded_score: 1.006 }],
  });
});

test("buildCorrectionPayload sends mixed changed criteria, feedback and penalty", () => {
  const fields = fieldsFromRecord(saved, criteria);
  fields.reason = "Mixed changes";
  fields[4] = "9";
  fields[5] = "8";
  fields.feedback_notes = "Reviewed";
  fields.penalty_percent = "25";
  assert.deepEqual(buildCorrectionPayload(fields, saved, criteria), {
    reason: "Mixed changes",
    feedback_notes: "Reviewed",
    penalty_percent: 25,
    criterion_scores: [
      { criterion_id: 4, awarded_score: 9 },
      { criterion_id: 5, awarded_score: 8 },
    ],
  });
});

test("scheduledBreakIntervals resolves clock and after-slot breaks", () => {
  const slots = [
    { slot_number: 1, scheduled_start: "2026-12-21T10:00:00Z" },
    { slot_number: 4, scheduled_start: "2026-12-21T10:30:00Z" },
  ];
  const intervals = scheduledBreakIntervals({
    slots,
    slotDurationMins: 10,
    breaks: [
      {
        break_type: "scheduled",
        after_slot_number: 1,
        duration_mins: 5,
      },
      {
        break_type: "scheduled",
        starts_at: "2026-12-21T11:00:00Z",
        ends_at: "2026-12-21T11:10:00Z",
      },
      {
        break_type: "live",
        starts_at: "2026-12-21T12:00:00Z",
        ends_at: "2026-12-21T12:05:00Z",
      },
      {
        break_type: "scheduled",
        after_slot_number: 99,
        duration_mins: 5,
      },
      {
        break_type: "scheduled",
        starts_at: "bad-date",
      },
    ],
  });
  assert.deepEqual(
    intervals.map(({ startsAt, endsAt }) => [
      startsAt.toISOString(),
      endsAt.toISOString(),
    ]),
    [
      ["2026-12-21T10:10:00.000Z", "2026-12-21T10:15:00.000Z"],
      ["2026-12-21T11:00:00.000Z", "2026-12-21T11:10:00.000Z"],
    ],
  );
  assert.deepEqual(
    scheduledBreakIntervals({
      slots,
      breaks: [
        { break_type: "scheduled", after_slot_number: 1, duration_mins: 5 },
      ],
    }),
    [],
  );
});

test("getActiveScheduledBreakEnd enforces clock and after-slot boundaries", () => {
  const slots = [
    { slot_number: 1, scheduled_start: "2026-12-21T10:00:00Z" },
  ];
  const breaks = [
    { break_type: "scheduled", after_slot_number: 1, duration_mins: 5 },
    {
      break_type: "scheduled",
      starts_at: "2026-12-21T11:00:00Z",
      ends_at: "2026-12-21T11:10:00Z",
    },
  ];
  const active = (now) =>
    getActiveScheduledBreakEnd({
      breaks,
      slots,
      slotDurationMins: 10,
      now,
    })?.toISOString() ?? null;
  assert.equal(active("2026-12-21T10:09:59Z"), null);
  assert.equal(active("2026-12-21T10:10:00Z"), "2026-12-21T10:15:00.000Z");
  assert.equal(active(new Date("2026-12-21T10:14:59Z")), "2026-12-21T10:15:00.000Z");
  assert.equal(active("2026-12-21T10:15:00Z"), null);
  assert.equal(active("2026-12-21T10:59:59Z"), null);
  assert.equal(active("2026-12-21T11:05:00Z"), "2026-12-21T11:10:00.000Z");
  assert.equal(active("2026-12-21T11:10:00Z"), null);
  assert.equal(active("not-a-date"), null);
  assert.equal(
    getActiveScheduledBreakEnd({ breaks, slots, slotDurationMins: 10 }),
    null,
  );
});

test("getActiveScheduledBreakEnd returns the latest end of overlapping breaks", () => {
  const result = getActiveScheduledBreakEnd({
    slots: [],
    slotDurationMins: 10,
    now: "2026-12-21T10:10:00Z",
    breaks: [
      {
        break_type: "scheduled",
        starts_at: "2026-12-21T10:00:00Z",
        ends_at: "2026-12-21T10:20:00Z",
      },
      {
        break_type: "scheduled",
        starts_at: "2026-12-21T10:05:00Z",
        ends_at: "2026-12-21T10:30:00Z",
      },
      {
        break_type: "live",
        starts_at: "2026-12-21T10:00:00Z",
        ends_at: "2026-12-21T10:45:00Z",
      },
    ],
  });
  assert.equal(result.toISOString(), "2026-12-21T10:30:00.000Z");
});
