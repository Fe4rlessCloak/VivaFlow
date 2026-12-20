import { api, date } from "./api";
import { Form, useRead } from "./ui";

export function History({ path }) {
  const { data, notice, refresh } = useRead(path);
  return (
    <>
      <button className="light" onClick={refresh}>
        Refresh history
      </button>
      {notice}
      {data?.length === 0 && <p>No records yet.</p>}
      {data?.map((r) =>
        r.summary ? (
          <details key={r.id}>
            <summary>
              {r.original_filename} · {date(r.created_at)} · {r.summary.applied}{" "}
              of {r.summary.total} applied
            </summary>
            {r.rows.map((row) => (
              <p key={row.row_number}>
                {row.reg_no} · {row.outcome} · {row.message}
              </p>
            ))}
          </details>
        ) : (
          <p key={r.id}>
            {date(r.changed_at || r.created_at)} · {r.event_type || r.field} ·{" "}
            {r.field
              ? JSON.stringify(r.previous_value) +
                " → " +
                JSON.stringify(r.new_value)
              : "Slot #" + (r.slot_id ?? "—")}{" "}
            · {r.reason}
          </p>
        ),
      )}
    </>
  );
}

function Consistency({ rows }) {
  return rows.map((r) => (
    <div key={r.ta_id} className="row">
      <span>
        {r.ta_full_name} ({r.evaluation_count})
      </span>
      <b>
        {r.average_final_score ?? r.average_awarded_percent ?? "—"} · Δ{" "}
        {r.deviation_percentage_points ?? "—"} pp {r.flagged && "· Review"}
      </b>
    </div>
  ));
}

function Bar({ label, value, maximum = 100, unit = "" }) {
  return (
    <label className="grid grid-cols-[1fr_2fr_auto] items-center gap-3 my-3">
      {label}
      {value == null ? (
        <span />
      ) : (
        <progress
          className="w-full accent-teal-700"
          max={maximum}
          value={value}
        />
      )}
      <span>{value == null ? "—" : value + unit}</span>
    </label>
  );
}

function Breakdown({ report }) {
  const { score_distribution: s, duration: d, penalty: p, per_ta } = report;
  const maximum = Math.max(d.planned_minutes, d.average_minutes ?? 0);
  return (
    <>
      <h2>Duration in minutes</h2>
      <Bar label="Planned" value={d.planned_minutes} maximum={maximum} />
      <Bar label="Actual mean" value={d.average_minutes} maximum={maximum} />
      <h2>Score distribution · {s.count} finalized</h2>
      {s.count ? (
        <>
          <Bar label="Minimum" value={s.min} />
          <Bar label="Median" value={s.median} />
          <Bar label="Mean" value={s.mean} />
          <Bar label="Maximum" value={s.max} />
        </>
      ) : (
        <p>No finalized scores yet.</p>
      )}
      <h2>Mean final score by TA</h2>
      {per_ta.map((t) => (
        <Bar
          key={t.ta_id}
          label={t.ta_full_name + " (" + t.evaluation_count + ")"}
          value={t.average_final_score}
        />
      ))}
      <h2>Late Penalties</h2>
      <p>
        {p.penalized_count} of {p.evaluated_count} penalized ·{" "}
        {p.override_count} overrides · {p.total_deduction} marks deducted in
        total
      </p>
      <Bar label="Mean penalty" value={p.average_penalty_percent} unit="%" />
    </>
  );
}

export default function Reports({ path, id }) {
  const analytics = useRead(path + "/analytics");
  const consistency = useRead(path + "/analytics/ta-consistency");
  const a = analytics.data,
    c = consistency.data;
  async function download() {
    const link = document.createElement("a");
    link.href = URL.createObjectURL(await api(path + "/grades/export"));
    link.download = "session-" + id + "-grades.csv";
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href), 1000);
  }
  return (
    <section>
      <div className="row">
        <h2>Instructor reports</h2>
        <button
          className="light"
          onClick={() => {
            analytics.refresh();
            consistency.refresh();
          }}
        >
          Update reports
        </button>
      </div>
      {analytics.notice}
      {a && (
        <>
          <p>
            {a.slot_progress.completed} of {a.slot_progress.total} Slots
            completed · {a.slot_progress.no_show} No-shows
          </p>
          <progress
            className="w-full"
            max={a.slot_progress.total}
            value={a.slot_progress.completed}
          />
          <Breakdown report={a} />
        </>
      )}
      {consistency.notice}
      {c && (
        <details>
          <summary>
            TA Consistency View · Mean {c.session_mean_final_score ?? "—"}
          </summary>
          <p>{c.note}</p>
          <Consistency rows={c.overall_by_ta} />
          {c.criteria.map((item) => (
            <div key={item.criterion_id}>
              <h2>
                {item.title} · Mean {item.session_mean_awarded_percent ?? "—"}%
              </h2>
              <Consistency rows={item.by_ta} />
            </div>
          ))}
        </details>
      )}
      <Form label="Download grades CSV" run={download} />
    </section>
  );
}
