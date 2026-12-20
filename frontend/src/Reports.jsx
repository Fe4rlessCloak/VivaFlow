import { useState } from "react";
import { api, date } from "./api";
import { Form, useRead } from "./ui";

function pageUrl(path, page, pageSize) {
  const query = new URLSearchParams({
    limit: String(pageSize + 1),
    offset: String((page - 1) * pageSize),
  }).toString();
  return path + (path.includes("?") ? "&" : "?") + query;
}

export function ImportDetails({ record: r, open = false }) {
  return (
    <details open={open}>
      <summary>
        {r.original_filename ?? "Submission import"} · {date(r.created_at)} ·{" "}
        {r.summary.applied} of {r.summary.total} applied
        {r.uploaded_by_id != null &&
          " · Uploaded by user #" + r.uploaded_by_id}
      </summary>
      {r.rows.map((row) => (
        <p key={row.row_number}>
          {row.reg_no} · {row.outcome} · {row.message}
        </p>
      ))}
    </details>
  );
}

export function History({ path }) {
  const pageSize = path.includes("/submission-imports") ? 50 : 100;
  const [paging, setPaging] = useState({ path, page: 1 });
  const page = paging.path === path ? paging.page : 1;
  const { data, notice, refresh } = useRead(pageUrl(path, page, pageSize));
  const go = (next) => setPaging({ path, page: next });
  const rows = data?.slice(0, pageSize);
  const hasMore = (data?.length ?? 0) > pageSize;
  return (
    <>
      <button type="button" className="light" onClick={refresh}>
        Refresh history
      </button>
      {notice}
      {rows?.length === 0 && (
        <p>{page === 1 ? "No records yet." : "No records on this page."}</p>
      )}
      {rows?.map((r) =>
        r.summary ? (
          <ImportDetails key={r.id} record={r} />
        ) : r.field !== undefined || r.changed_at !== undefined ? (
          <p key={r.id}>
            {date(r.changed_at || r.created_at)} · {r.field}
            {r.criterion_id != null && " · criterion #" + r.criterion_id}
            {" · "}
            {JSON.stringify(r.previous_value)} → {JSON.stringify(r.new_value)}
            {" · "}
            {r.reason}
            {" · "}
            {r.changed_by_id == null
              ? "Changed by system"
              : "Changed by user #" + r.changed_by_id}
          </p>
        ) : (
          <p key={r.id}>
            {date(r.created_at)} · {r.event_type} · Slot #
            {r.slot_id ?? "—"}
            {r.delta_minutes != null &&
              " · delta " + r.delta_minutes + " min"}
            {" · "}
            {r.actor_id == null ? "System" : "user #" + r.actor_id}
            {r.reason && " · " + r.reason}
          </p>
        ),
      )}
      <div className="row">
        <button
          type="button"
          className="light"
          disabled={page <= 1}
          onClick={() => go(page - 1)}
        >
          Previous
        </button>
        <span>Page {page}</span>
        <button
          type="button"
          className="light"
          disabled={!hasMore}
          onClick={() => go(page + 1)}
        >
          Next
        </button>
      </div>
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
          aria-label={label}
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
            aria-label="Slots completed"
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
