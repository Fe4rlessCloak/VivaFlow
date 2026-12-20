import { useState, useEffect, useCallback, useRef } from "react";
import { api, date, optional } from "./api";
import { Form, Status, useRead } from "./ui";

function readSavedSlots(key) {
  try {
    const stored = localStorage.getItem(key);
    if (!stored) return {};
    const parsed = JSON.parse(stored);
    return parsed && typeof parsed === "object" && !Array.isArray(parsed)
      ? parsed
      : {};
  } catch {
    return {};
  }
}

export default function Student({ user, id, path }) {
  const [state, setState] = useState({});
  const [version, setVersion] = useState(0);
  const [liveClosed, setLiveClosed] = useState(false);
  const refresh = useCallback(() => {
    setLiveClosed(false);
    setVersion((v) => v + 1);
  }, []);
  const handleLiveClosed = useCallback(() => setLiveClosed(true), []);
  const key = "vf.slots." + user.id;
  function save(title) {
    const saved = readSavedSlots(key);
    if (title) saved[id] = title;
    else delete saved[id];
    try {
      localStorage.setItem(key, JSON.stringify(saved));
    } catch {
      // localStorage is an optional shortcut; the server stays authoritative.
    }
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
            readSavedSlots(key)[id] ||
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
          {slot.requeue_count > 0 && <Requeued count={slot.requeue_count} />}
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
            <Result path={path} version={version} />
          ) : slot.status === "no_show" ? (
            <>
              <Status value="no_show" />
              {liveClosed ? (
                <p>This Evaluation Session is closed.</p>
              ) : (
                <NoShowWatch
                  path={path}
                  onReinstated={refresh}
                  onClosed={handleLiveClosed}
                />
              )}
            </>
          ) : (
            <Live
              path={path}
              refresh={refresh}
              slotRequeued={slot.requeue_count > 0}
            />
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

function liveAnnouncement(data) {
  const parts = ["Status " + data.slot.status.replaceAll("_", " ")];
  if (data.position != null) parts.push("Position " + data.position);
  parts.push(
    data.estimated_start
      ? "Estimated start " + date(data.estimated_start)
      : "Estimated start unavailable",
  );
  if (data.slot_in_progress)
    parts.push(
      "Viva in progress, projected end " + date(data.current_projected_end),
    );
  if (data.on_break) parts.push("On break until " + date(data.break_ends_at));
  else if (data.break_status === "pending")
    parts.push(
      "Break pending, projected end " + date(data.pending_break_ends_at),
    );
  if (data.slot.requeue_count > 0) parts.push("Slot re-queued");
  return parts.join(". ") + ".";
}

function Requeued({ count }) {
  const times = count === 1 ? "time" : "times";
  return (
    <span
      className="badge"
      title={`Re-queued ${count} ${times}`}
      aria-label={`Re-queued ${count} ${times}`}
    >
      Re-queued
    </span>
  );
}

function NoShowWatch({ path, onReinstated, onClosed }) {
  const { data, notice } = useRead(path + "/me/live", 5000, onClosed);
  const notified = useRef(false);
  useEffect(() => {
    if (!data) return;
    if (data.slot.status === "no_show") {
      notified.current = false;
      return;
    }
    if (notified.current) return;
    notified.current = true;
    onReinstated();
  }, [data, onReinstated]);
  return (
    <>
      {notice}
      {data?.slot.status === "no_show" && (
        <p>Watching for staff to reinstate your Slot.</p>
      )}
    </>
  );
}

function Live({ path, refresh, slotRequeued }) {
  const {
    data,
    notice,
    refresh: reload,
  } = useRead(path + "/me/live", 5000, refresh);
  useEffect(() => {
    if (data?.slot.status === "completed") refresh();
  }, [data?.slot.status, refresh]);
  return (
    <>
      {notice}
      <p className="sr-only" aria-live="polite" aria-atomic="true">
        {data ? liveAnnouncement(data) : ""}
      </p>
      {data && (
        <>
          <Status value={data.slot.status} />
          {data.slot.requeue_count > 0 && !slotRequeued && (
            <Requeued count={data.slot.requeue_count} />
          )}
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

function Result({ path, version }) {
  const { data, notice, refresh: reload } = useRead(
    path + "/me/evaluation",
  );
  const seenVersion = useRef(version);
  useEffect(() => {
    if (seenVersion.current === version) return;
    seenVersion.current = version;
    reload();
  }, [version, reload]);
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
