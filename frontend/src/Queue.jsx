import { useState, useEffect, useRef } from "react";
import { api, date, optional } from "./api";
import { Field, Form, Status, useRead } from "./ui";
import { History } from "./Reports";
import {
  buildCompletionPayload,
  buildCorrectionPayload,
  buildDraftPayload,
  fieldsFromRecord,
  getActiveScheduledBreakEnd,
} from "./queueLogic";

function readRememberedBreak(key) {
  try {
    const value = globalThis.localStorage?.getItem(key);
    return value && value.trim() ? value.trim() : null;
  } catch {
    return null;
  }
}

function rememberBreak(key, value) {
  try {
    if (value === null || value === undefined || value === "") {
      globalThis.localStorage?.removeItem(key);
    } else {
      globalThis.localStorage?.setItem(key, String(value));
    }
  } catch {
    // Ignore unavailable storage; the ID can still be entered manually.
  }
}

export default function Queue({ lane, path, session, owner, onClosed }) {
  const url = path + "/lanes/" + lane.id;
  const { data: q, notice, refresh } = useRead(url + "/queue", 5000, onClosed);
  const key = "vf.break." + url;
  const [breakId, setBreakId] = useState(() => readRememberedBreak(key));
  const ignoreInactiveSnapshot = useRef(0);
  const seenSnapshot = useRef(null);
  useEffect(() => {
    if (!q || seenSnapshot.current === q) return;
    seenSnapshot.current = q;
    const hasLiveBreak =
      ["active", "pending"].includes(q.break_status) || q.on_break;
    if (hasLiveBreak) {
      ignoreInactiveSnapshot.current = 0;
      return;
    }
    if (ignoreInactiveSnapshot.current > 0) {
      ignoreInactiveSnapshot.current -= 1;
      return;
    }
    // Only clear the stored ID if it is still the one this component
    // remembered; another tab may have posted a new Break in the meantime.
    if (breakId !== null && readRememberedBreak(key) === breakId) {
      rememberBreak(key, null);
    }
    setBreakId(null);
  }, [q, key, breakId]);
  async function post(route, body) {
    try {
      return await api(route, "POST", body);
    } finally {
      refresh();
    }
  }
  if (!q) return notice;

  const laneBreaks =
    lane?.breaks ??
    session?.lanes?.find((item) => item.id === q.lane_id)?.breaks ??
    [];
  const laneSlots =
    q.slots.length > 0
      ? q.slots
      : (session?.slots ?? []).filter((slot) => slot.lane_id === q.lane_id);
  const scheduledBreakEnd = getActiveScheduledBreakEnd({
    breaks: laneBreaks,
    slots: laneSlots,
    slotDurationMins: q.slot_duration_mins ?? session?.slot_duration_mins,
    now: q.now,
  });
  const onBreak = Boolean(q.on_break || scheduledBreakEnd);
  const bookedSlots = q.slots.filter((t) => t.student_id);
  const completedCount = bookedSlots.filter(
    (t) => t.status === "completed",
  ).length;
  const liveSummary = [
    q.in_progress_slot_id
      ? `Viva in progress, projected end ${date(q.current_projected_end)}.`
      : null,
    q.on_break ? `Live Break ends ${date(q.break_ends_at)}.` : null,
    scheduledBreakEnd
      ? `Scheduled Break ends ${date(scheduledBreakEnd)}.`
      : null,
    q.break_status === "pending" ? "Live Break pending." : null,
    `${completedCount} of ${bookedSlots.length} booked Slots completed.`,
  ]
    .filter(Boolean)
    .join(" ");

  async function startSlot(slotPath) {
    try {
      return await post(slotPath + "/start");
    } catch (error) {
      if (error.code === "lane_on_break" && error.details?.break_ends_at) {
        throw Error(
          `Lane is on a Break until ${date(error.details.break_ends_at)}.`,
        );
      }
      throw error;
    }
  }

  return (
    <section>
      {notice}
      <small>Live · 5 second updates</small>
      <p
        className="text-sm text-slate-600"
        aria-live="polite"
        aria-atomic="true"
      >
        {liveSummary}
      </p>
      <h2>
        Lane {q.lane_order} · {q.ta_full_name}
      </h2>
      {!q.slots.some((t) => t.student_id) && (
        <p>No students assigned to this Lane.</p>
      )}
      {q.in_progress_slot_id && (
        <p>Current viva · projected end {date(q.current_projected_end)}</p>
      )}
      {q.on_break && <p>Break ends {date(q.break_ends_at)}</p>}
      {scheduledBreakEnd && (
        <p>Scheduled Break ends {date(scheduledBreakEnd)}</p>
      )}
      {q.break_status === "pending" && <p>Break pending</p>}
      <details>
        <summary>Live Break</summary>
        {["active", "pending"].includes(q.break_status) ? (
          <>
            <p>
              {breakId
                ? `Remembered Live Break ID on this browser: #${breakId}. The server checks this ID when you submit.`
                : "Enter the Live Break ID to end or cancel it."}
            </p>
            <Form
              label={q.break_status === "active" ? "End Break" : "Cancel Break"}
              run={async ({ id }) => {
                const result = await post(
                  url +
                    "/live-breaks/" +
                    id +
                    (q.break_status === "active" ? "/end" : "/cancel"),
                );
                ignoreInactiveSnapshot.current = 0;
                rememberBreak(key, null);
                setBreakId(null);
                return result;
              }}
            >
              <Field
                key={breakId ?? "manual"}
                name="id"
                type="number"
                min="1"
                label={
                  breakId
                    ? "Live Break ID (remembered on this browser)"
                    : "Live Break ID (enter manually)"
                }
                defaultValue={breakId ?? ""}
              />
            </Form>
          </>
        ) : (
          <Form
            label="Post Break"
            run={async (body) => {
              const result = await post(url + "/live-breaks", body);
              if (result?.id !== undefined && result?.id !== null) {
                ignoreInactiveSnapshot.current = 1;
                rememberBreak(key, result.id);
                setBreakId(String(result.id));
              }
            }}
          >
            <Field name="duration_mins" type="number" min="1" />
            <Field name="note" required={false} />
          </Form>
        )}
      </details>
      {q.slots
        .filter((t) => t.student_id)
        .map((t) => {
          const slotPath = path + "/slots/" + t.id;
          return (
            <article key={t.id}>
              <div className="row">
                <b>
                  {t.id === q.in_progress_slot_id
                    ? "Current · "
                    : t.id === q.next_unresolved_slot_id
                      ? "Next · "
                      : ""}
                  #{t.queue_position} · {t.student_full_name} ·{" "}
                  {t.student_registration_number}
                </b>
                <span className="flex items-center gap-2">
                  {t.requeue_count > 0 && (
                    <span
                      className="badge waiting"
                      title={`Re-queued ${t.requeue_count} time(s)`}
                    >
                      Re-queued
                      {t.requeue_count > 1 ? ` ×${t.requeue_count}` : ""}
                    </span>
                  )}
                  <Status value={t.status} />
                </span>
              </div>
              <p>
                Slot {t.slot_number} · Scheduled {date(t.scheduled_start)} · ETA{" "}
                {date(t.estimated_start)}
              </p>
              {t.status === "checked_in" &&
                q.next_unresolved_slot_id === t.id &&
                !onBreak &&
                !q.in_progress_slot_id && (
                  <Form label="Start viva" run={() => startSlot(slotPath)} />
                )}
              {["in_progress", "completed"].includes(t.status) ? (
                <Evaluation
                  key={t.status}
                  slot={t}
                  path={path}
                  session={session}
                  owner={owner}
                  refresh={refresh}
                />
              ) : (
                <details>
                  <summary>Queue override</summary>
                  <Form
                    run={(body, action) => post(slotPath + "/" + action, body)}
                  >
                    <Field name="reason" />
                    {t.status === "no_show" ? (
                      <button value="reinstate">Reinstate</button>
                    ) : (
                      <>
                        <button value="no-show">Mark No-show</button>
                        {t.status === "waiting" && (
                          <button value="requeue">Re-queue</button>
                        )}
                      </>
                    )}
                  </Form>
                </details>
              )}
            </article>
          );
        })}
      <details>
        <summary>Queue events</summary>
        <History path={url + "/queue-events"} />
      </details>
    </section>
  );
}

export function Evaluation({ slot, path, session, owner, refresh }) {
  const done = slot.status === "completed";
  const [open, setOpen] = useState(!done);
  return (
    <details open={open} onToggle={(e) => setOpen(e.currentTarget.open)}>
      <summary>
        Evaluation · Lane #{slot.lane_id} · Slot {slot.slot_number} · Student #
        {slot.student_id}
      </summary>
      {open && (
        <Scores
          url={path + "/slots/" + slot.id}
          session={session}
          done={done}
          owner={owner}
          refresh={refresh}
        />
      )}
    </details>
  );
}

function Scores({ url, session, done, owner, refresh }) {
  const [record, setRecord] = useState();
  const [fields, setFields] = useState(null);
  const [error, setError] = useState("");
  const endpoint = url + "/evaluation";
  const criteria = session?.rubric_criteria ?? [];
  useEffect(() => {
    api(endpoint)
      .catch(optional)
      .then((value) => {
        setRecord(value);
        setFields(fieldsFromRecord(value, criteria));
      })
      .catch((e) => setError(e.message));
  }, [endpoint]);
  if (error) return <p role="alert">{error}</p>;
  if (record === undefined) return <p>Loading…</p>;
  if (done && !record) return <p>Evaluation unavailable.</p>;
  const values = fields ?? fieldsFromRecord(record, criteria);
  function updateField(name, value) {
    setFields({
      ...(fields ?? fieldsFromRecord(record, criteria)),
      [name]: value,
    });
  }
  async function submit(form, action) {
    if (done) {
      const body = buildCorrectionPayload(form, record, criteria);
      const updated = await api(endpoint + "/corrections", "POST", body);
      setRecord(updated);
      setFields(fieldsFromRecord(updated, criteria));
      return "Correction recorded.";
    }
    if (action === "finish") {
      const body = buildCompletionPayload(form, criteria);
      if (!confirm("Finalize marks and complete this Slot?")) return;
      await api(url + "/complete", "POST", body);
      refresh();
      return;
    }
    const body = buildDraftPayload(form, record, criteria);
    const saved = await api(endpoint, "PUT", body);
    setRecord(saved);
    setFields(fieldsFromRecord(saved, criteria));
    return "Draft saved.";
  }
  return (
    <>
      {done && (
        <>
          <h2>
            Final score {record.final_score} · Late Penalty{" "}
            {record.penalty_percent}%
          </h2>
          {record.criterion_scores.map((c) => (
            <p key={c.criterion_id}>
              {c.title} · {c.awarded_score}/{c.max_score}
            </p>
          ))}
          <p>{record.feedback_notes}</p>
          <History key={record.updated_at} path={endpoint + "/audit-logs"} />
        </>
      )}
      {(!done || owner) && (
        <Form run={submit}>
          <div className="fields">
            {criteria.map((c) => (
              <Field
                key={c.id}
                type="number"
                min="0"
                max={c.max_score}
                step="any"
                required={done}
                name={String(c.id)}
                label={
                  c.title + " / " + c.max_score + " (" + c.weight_percent + "%)"
                }
                value={values[String(c.id)] ?? ""}
                onChange={(e) => updateField(String(c.id), e.target.value)}
              />
            ))}
          </div>
          <label>
            Private feedback
            <textarea
              name="feedback_notes"
              value={values.feedback_notes ?? ""}
              onChange={(e) => updateField("feedback_notes", e.target.value)}
            />
          </label>
          {done ? (
            <>
              <Field
                name="penalty_percent"
                label="Override penalty % (optional)"
                required={false}
                type="number"
                min="0"
                max="100"
                step="any"
                value={values.penalty_percent ?? ""}
                onChange={(e) => updateField("penalty_percent", e.target.value)}
              />
              <Field
                name="reason"
                value={values.reason ?? ""}
                onChange={(e) => updateField("reason", e.target.value)}
              />
              <button>Correct Evaluation</button>
            </>
          ) : (
            <>
              <button value="draft" className="light">
                Save draft
              </button>
              <button value="finish">Finalize and complete</button>
            </>
          )}
        </Form>
      )}
    </>
  );
}
