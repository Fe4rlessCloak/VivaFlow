import { useState, useEffect } from "react";
import { api, date, optional } from "./api";
import { Field, Form, Status, useRead } from "./ui";
import { History } from "./Reports";

export default function Queue({ lane, path, session, owner }) {
  const url = path + "/lanes/" + lane.id;
  const { data: q, notice, refresh } = useRead(url + "/queue", 5000);
  const key = "vf.break." + url;
  const [breakId, setBreakId] = useState(localStorage.getItem(key));
  async function post(route, body) {
    try {
      return await api(route, "POST", body);
    } finally {
      refresh();
    }
  }
  if (!q) return notice;
  return (
    <section>
      {notice}
      <small>Live · 5 second updates</small>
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
      {q.break_status === "pending" && <p>Break pending</p>}
      <details>
        <summary>Live Break</summary>
        {["active", "pending"].includes(q.break_status) ? (
          <Form
            label={q.break_status === "active" ? "End Break" : "Cancel Break"}
            run={({ id }) =>
              post(
                url +
                  "/live-breaks/" +
                  id +
                  (q.break_status === "active" ? "/end" : "/cancel"),
              )
            }
          >
            <Field
              name="id"
              type="number"
              min="1"
              label="Live Break ID"
              defaultValue={breakId}
            />
          </Form>
        ) : (
          <Form
            label="Post Break"
            run={async (body) => {
              const result = await post(url + "/live-breaks", body);
              localStorage.setItem(key, result.id);
              setBreakId(result.id);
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
                <Status value={t.status} />
              </div>
              <p>
                Slot {t.slot_number} · Scheduled {date(t.scheduled_start)} · ETA{" "}
                {date(t.estimated_start)}
              </p>
              {t.status === "checked_in" &&
                q.next_unresolved_slot_id === t.id &&
                !q.on_break &&
                !q.in_progress_slot_id && (
                  <Form
                    label="Start viva"
                    run={() => post(slotPath + "/start")}
                  />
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
  const [error, setError] = useState("");
  const endpoint = url + "/evaluation";
  useEffect(() => {
    api(endpoint)
      .catch(optional)
      .then(setRecord)
      .catch((e) => setError(e.message));
  }, [endpoint]);
  if (error) return <p role="alert">{error}</p>;
  if (record === undefined) return <p>Loading…</p>;
  if (done && !record) return <p>Evaluation unavailable.</p>;
  async function submit(fields, action) {
    const criterion_scores = session.rubric_criteria
      .filter((c) => fields[c.id] !== "")
      .map((c) => ({
        criterion_id: c.id,
        awarded_score: Number(fields[c.id]),
      }));
    const body = { criterion_scores, feedback_notes: fields.feedback_notes };
    if (done) {
      body.reason = fields.reason;
      if (fields.penalty_percent !== "")
        body.penalty_percent = Number(fields.penalty_percent);
      setRecord(await api(endpoint + "/corrections", "POST", body));
      return "Correction recorded.";
    }
    if (action === "finish") {
      if (criterion_scores.length !== session.rubric_criteria.length)
        throw Error("Score every criterion first.");
      if (!confirm("Finalize marks and complete this Slot?")) return;
      await api(url + "/complete", "POST", body);
      refresh();
    } else {
      setRecord(await api(endpoint, "PUT", body));
      return "Draft saved.";
    }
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
        <Form run={submit} key={record?.updated_at}>
          <div className="fields">
            {session.rubric_criteria.map((c) => (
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
                defaultValue={
                  record?.criterion_scores.find((r) => r.criterion_id === c.id)
                    ?.awarded_score
                }
              />
            ))}
          </div>
          <label>
            Private feedback
            <textarea
              name="feedback_notes"
              defaultValue={record?.feedback_notes}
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
              />
              <Field name="reason" />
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
