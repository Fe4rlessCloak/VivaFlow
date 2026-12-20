import { useState, useEffect, useCallback } from "react";
import { api, date, optional } from "./api";
import { Form, Status, useRead } from "./ui";

export default function Student({ user, id, path }) {
  const [state, setState] = useState({});
  const [version, setVersion] = useState(0);
  const refresh = useCallback(() => setVersion((v) => v + 1), []);
  const key = "vf.slots." + user.id;
  function save(title) {
    const saved = JSON.parse(localStorage.getItem(key) || "{}");
    if (title) saved[id] = title;
    else delete saved[id];
    localStorage.setItem(key, JSON.stringify(saved));
  }
  useEffect(() => {
    let cancelled = false;
    async function load() {
      const [session, slot] = await Promise.all([
        api(path).catch(optional),
        api(path + "/me/slot").catch(optional),
      ]);
      if (cancelled) return;
      if (slot)
        save(
          session?.title ||
            JSON.parse(localStorage.getItem(key) || "{}")[id] ||
            "Evaluation Session",
        );
      setState({ session, slot });
    }
    load().catch((e) => !cancelled && setState({ error: e.message }));
    return () => {
      cancelled = true;
    };
  }, [path, version]);
  const { session, slot, error } = state;
  async function book(s) {
    try {
      if (slot) {
        await api(path + "/slots/" + s.id + "/booking", "DELETE");
        save(null);
      } else {
        await api(path + "/slots/" + s.id + "/book", "POST");
        save(session.title);
      }
    } finally {
      refresh();
    }
  }
  return (
    <>
      <div className="row">
        <h1>
          {session?.title || "Evaluation Session"} · #{id}
        </h1>
        <button className="light" onClick={refresh}>
          Refresh
        </button>
      </div>
      {error && <p role="alert">{error}</p>}
      {session === undefined && !error && <p>Loading…</p>}
      {session === null && !slot && (
        <p>No accessible Evaluation Session or booked Slot for this ID.</p>
      )}
      {slot && (
        <section>
          <small>My Slot</small>
          <h2>
            Slot {slot.slot_number} · {date(slot.scheduled_start)}
          </h2>
          <p>
            Lane ID {slot.lane_id} · Keep Evaluation Session ID {id} for live
            access.
          </p>
          {session ? (
            <Form
              label="Cancel booking"
              confirmText="Release your Slot?"
              run={() => book(slot)}
            />
          ) : slot.status === "completed" ? (
            <Result path={path} />
          ) : slot.status === "no_show" ? (
            <Status value="no_show" />
          ) : (
            <Live path={path} refresh={refresh} />
          )}
        </section>
      )}
      {session && !slot && (
        <>
          <p>Choose one available Slot. Times use your device clock.</p>
          {session.lanes.map((l) => (
            <section key={l.id}>
              <h2>
                Lane {l.lane_order} · {l.ta_full_name}
              </h2>
              <div className="flex flex-wrap gap-3">
                {session.slots
                  .filter((s) => s.lane_id === l.id && s.status === "open")
                  .map((s) => (
                    <Form
                      key={s.id}
                      label={date(s.scheduled_start)}
                      run={() => book(s)}
                    />
                  ))}
                {!session.slots.some(
                  (s) => s.lane_id === l.id && s.status === "open",
                ) && "No free Slots"}
              </div>
            </section>
          ))}
        </>
      )}
    </>
  );
}

function Live({ path, refresh }) {
  const {
    data,
    notice,
    refresh: reload,
  } = useRead(path + "/me/live", 5000, refresh);
  useEffect(() => {
    if (data?.slot.status === "completed") refresh();
  }, [data?.slot.status]);
  return (
    <>
      {notice}
      {data && (
        <>
          <Status value={data.slot.status} />
          <p>
            {data.slot_in_progress
              ? "Viva in progress · projected end " +
                date(data.current_projected_end)
              : "No viva in progress"}
          </p>
          {data.break_status === "pending" && (
            <p>
              Break pending · projected end {date(data.pending_break_ends_at)}
            </p>
          )}
          <h2>
            Position {data.position ?? "—"} · ETA {date(data.estimated_start)}
          </h2>
          <p>
            {data.on_break
              ? "Break until " + date(data.break_ends_at)
              : "Live queue · updates every 5 seconds"}
          </p>
          {data.slot.status === "waiting" && (
            <Form
              label="Check in"
              run={async () => {
                await api(
                  path + "/slots/" + data.slot.id + "/check-in",
                  "POST",
                );
                reload();
              }}
            />
          )}
        </>
      )}
    </>
  );
}

function Result({ path }) {
  const { data, notice } = useRead(path + "/me/evaluation");
  return (
    <>
      {notice}
      {data && (
        <>
          <h1>{data.final_score} / 100</h1>
          <p>
            Weighted total {data.raw_weighted_score} · Late Penalty{" "}
            {data.penalty_percent}%
          </p>
          {data.criterion_scores.map((c) => (
            <div className="row" key={c.criterion_id}>
              {c.title} ({c.weight_percent}%)
              <b>
                {c.awarded_score} / {c.max_score}
              </b>
            </div>
          ))}
        </>
      )}
    </>
  );
}
