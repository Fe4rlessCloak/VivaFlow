import { useState } from "react";
import { api, date } from "./api";
import { Form, Field, Status, useRead } from "./ui";
import Queue, { Evaluation } from "./Queue";
import Reports, { History, ImportDetails } from "./Reports";

function localTime(value) {
  if (!value) return "";
  const d = new Date(value);
  return new Date(d.getTime() - d.getTimezoneOffset() * 60000)
    .toISOString()
    .slice(0, 16);
}

export function Setup({ session: s, done }) {
  const dates = ["start_time", "end_time", "submission_deadline"];
  async function save(body) {
    for (const name of dates) body[name] = new Date(body[name]).toISOString();
    body.penalty_tiers = body.penalty_tiers.trim()
      ? body.penalty_tiers
          .trim()
          .split(/\s+/)
          .map((pair) => {
            if (!/^\d+=\d+(\.\d+)?$/.test(pair))
              throw Error("Use minutes=percent, separated by spaces.");
            const [min_late_minutes, penalty_percent] = pair
              .split("=")
              .map(Number);
            return { min_late_minutes, penalty_percent };
          })
      : [];
    const result = await api(
      s ? "/sessions/" + s.id : "/sessions",
      s ? "PATCH" : "POST",
      body,
    );
    done(result);
    return "Draft saved.";
  }
  return (
    <Form label="Save draft" run={save}>
      <p>
        Enter dates in device time (
        {Intl.DateTimeFormat().resolvedOptions().timeZone}).
      </p>
      <div className="fields">
        <Field name="title" defaultValue={s?.title} />
        <Field name="course_code" defaultValue={s?.course_code} />
        {dates.map((name) => (
          <Field
            key={name}
            name={name}
            type="datetime-local"
            defaultValue={localTime(s?.[name])}
          />
        ))}
        <Field
          name="slot_duration_mins"
          type="number"
          min="1"
          defaultValue={s?.slot_duration_mins ?? 10}
        />
        <Field
          name="grace_minutes"
          type="number"
          min="0"
          defaultValue={s?.grace_minutes ?? 5}
        />
        <Field
          name="requeue_window"
          type="number"
          min="0"
          defaultValue={s?.requeue_window ?? 3}
        />
        <Field
          name="penalty_tiers"
          label="Late minutes=percent"
          required={false}
          placeholder="0=5 60=10"
          defaultValue={s?.penalty_tiers
            .map((t) => t.min_late_minutes + "=" + t.penalty_percent)
            .join(" ")}
        />
      </div>
    </Form>
  );
}

function CriterionFields({ criterion }) {
  return (
    <div className="fields">
      <Field name="title" defaultValue={criterion?.title} />
      <Field
        name="max_score"
        min="0.01"
        step="any"
        type="number"
        defaultValue={criterion?.max_score}
      />
      <Field
        name="weight_percent"
        type="number"
        min="0.01"
        max="100"
        step="any"
        defaultValue={criterion?.weight_percent}
      />
    </div>
  );
}

function Draft({ s, change }) {
  const remove = (url) => (
    <Form
      label="Remove"
      confirmText="Remove this draft item?"
      run={() => change(url, "DELETE")}
    />
  );
  return (
    <>
      <details>
        <summary>Edit schedule</summary>
        <Setup session={s} done={() => change()} />
      </details>
      <section>
        <h2>Rubric · {s.rubric_weight_total} / 100%</h2>
        {s.rubric_criteria.map((c) => (
          <div className="row" key={c.id}>
            {c.title} · {c.max_score} marks · {c.weight_percent}%{" "}
            <details>
              <summary>Edit criterion</summary>
              <Form
                label="Save criterion"
                run={async (body) => {
                  await change("/rubric-criteria/" + c.id, "PATCH", body);
                  return "Criterion saved.";
                }}
              >
                <CriterionFields criterion={c} />
              </Form>
            </details>
            {remove("/rubric-criteria/" + c.id)}
          </div>
        ))}
        <Form
          label="Add criterion"
          reset
          run={(body) => change("/rubric-criteria", "POST", body)}
        >
          <CriterionFields />
        </Form>
      </section>
      <section>
        <h2>Assign a teaching assistant</h2>
        <p>Ask the TA for the user ID on their profile.</p>
        <Form
          label="Add Lane"
          reset
          run={(body) => change("/lanes", "POST", body)}
        >
          <Field name="ta_id" label="TA user ID" type="number" min="1" />
        </Form>
        {s.lanes.map((l) => {
          const url = "/lanes/" + l.id;
          return (
            <div key={l.id}>
              <div className="row">
                <h2>
                  Lane {l.lane_order} · TA #{l.ta_id}
                </h2>
                {remove(url)}
              </div>
              {l.breaks.map((b) => (
                <div key={b.id} className="row">
                  {b.after_slot_number
                    ? "After Slot " +
                      b.after_slot_number +
                      " · " +
                      b.duration_mins +
                      " min"
                    : date(b.starts_at) + " – " + date(b.ends_at)}
                  {remove(url + "/breaks/" + b.id)}
                </div>
              ))}
              <Form
                label="Schedule Break"
                reset
                run={(body) => change(url + "/breaks", "POST", body)}
              >
                <div className="fields">
                  <Field name="after_slot_number" type="number" min="1" />
                  <Field name="duration_mins" type="number" min="1" />
                </div>
              </Form>
            </div>
          );
        })}
      </section>
    </>
  );
}

function Directory() {
  const [query, setQuery] = useState("");
  const { data, notice } = useRead(
    "/students?search=" + encodeURIComponent(query),
  );
  return (
    <details>
      <summary>Find student IDs</summary>
      <Form label="Search" run={({ search }) => setQuery(search)}>
        <Field name="search" label="Name, email or registration number" />
      </Form>
      {notice}
      {data?.map((u) => (
        <p key={u.id}>
          #{u.id} · {u.full_name} · {u.registration_number}
        </p>
      ))}
    </details>
  );
}

function Allocation({ s, owner, change }) {
  const [report, setReport] = useState(null);
  return (
    <>
      {owner && <Directory />}
      <details>
        <summary>Auto-assign</summary>
        <Form
          label="Assign free Slots"
          run={async ({ entries }) => {
            const parsed = entries
              .split(/\r?\n/)
              .map((line) => line.trim())
              .filter(Boolean);
            if (!parsed.length)
              throw Error("Enter at least one registration number or email.");
            setReport(
              await change("/auto-assign", "POST", { entries: parsed }),
            );
          }}
        >
          <label>
            Registration numbers or emails, one per line
            <textarea required name="entries" />
          </label>
        </Form>
        {report?.summary && (
          <p>
            {report.summary.total} entries · {report.summary.assigned}{" "}
            assigned · {report.summary.already_booked} already booked ·{" "}
            {report.summary.unmatched} unmatched · {report.summary.ineligible}{" "}
            ineligible · {report.summary.invalid} invalid ·{" "}
            {report.summary.overflow} overflow
          </p>
        )}
        {report?.entries.map((e) => (
          <p key={e.row_number}>
            {e.input} · {e.outcome.replaceAll("_", " ")} · {e.message}
          </p>
        ))}
      </details>
      {s.lanes.map((l) => (
        <details key={l.id}>
          <summary>
            Lane {l.lane_order} · TA #{l.ta_id}
          </summary>
          {s.slots
            .filter((t) => t.lane_id === l.id)
            .map((t) => (
              <div className="row" key={t.id}>
                <span>
                  Slot {t.slot_number} · {date(t.scheduled_start)}
                </span>
                {t.student_id ? (
                  "Student #" + t.student_id
                ) : (
                  <Status value={t.status} />
                )}
                {owner && !t.student_id && (
                  <Form
                    label="Assign"
                    run={(body) =>
                      change("/slots/" + t.id + "/assignment", "PUT", body)
                    }
                  >
                    <Field name="student_id" type="number" min="1" />
                  </Form>
                )}
              </div>
            ))}
        </details>
      ))}
    </>
  );
}

export default function Staff({ user, path, id }) {
  const { data: s, notice, refresh } = useRead(path);
  const owner = user.role === "instructor";
  const [upload, setUpload] = useState(null);
  async function change(url, method = "POST", body) {
    if (!url) {
      refresh();
      return;
    }
    try {
      return await api(path + url, method, body);
    } finally {
      refresh();
    }
  }
  if (!s) return notice;
  const next = { draft: "publish", open: "start", active: "complete" }[
    s.status
  ];
  return (
    <>
      {notice}
      <div className="row">
        <div>
          <small>
            {s.course_code} · #{id}
          </small>
          <h1>{s.title}</h1>
          <Status value={s.status} />
        </div>
        <button className="light" onClick={refresh}>
          Refresh
        </button>
      </div>
      <p>
        {date(s.start_time)} – {date(s.end_time)} · {s.slot_duration_mins}{" "}
        minutes per Slot · Deadline {date(s.submission_deadline)}
      </p>
      {owner && next && (
        <Form
          label={next[0].toUpperCase() + next.slice(1) + " Evaluation Session"}
          confirmText={
            {
              draft: "Publish and lock all settings?",
              open: "Start and close booking?",
              active: "Complete and lock all scores?",
            }[s.status]
          }
          run={() => change("/" + next)}
        />
      )}
      {owner && s.status === "draft" && <Draft s={s} change={change} />}
      {s.status === "open" && (
        <Allocation s={s} owner={owner} change={change} />
      )}
      {s.status === "active" &&
        s.lanes.map((l) => (
          <Queue
            key={l.id}
            lane={l}
            path={path}
            session={s}
            owner={owner}
            onClosed={refresh}
          />
        ))}
      {s.status === "completed" &&
        s.slots
          .filter((t) => t.status === "completed")
          .map((t) => (
            <Evaluation
              key={t.id}
              slot={t}
              path={path}
              session={s}
              owner={false}
            />
          ))}
      {["active", "completed"].includes(s.status) && owner && (
        <Reports path={path} id={id} />
      )}
      {s.status !== "draft" && (
        <details>
          <summary>Submission Imports</summary>
          {s.status !== "completed" && (
            <Form
              label="Upload CSV"
              run={async ({ file }) => {
                const form = new FormData();
                form.append("file", file);
                setUpload(await change("/submission-imports", "POST", form));
              }}
            >
              <Field
                type="file"
                accept=".csv"
                name="file"
                label="CSV header reg_no,submitted_at"
              />
            </Form>
          )}
          {upload && (
            <div>
              <h2>Latest upload</h2>
              <ImportDetails record={upload} open />
            </div>
          )}
          <History key={upload?.id} path={path + "/submission-imports"} />
        </details>
      )}
    </>
  );
}
