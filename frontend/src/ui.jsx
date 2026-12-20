import { useState, useEffect, useCallback } from "react";
import { api } from "./api";

export function useRead(path, interval = 0, onClosed) {
  const [data, setData] = useState(null);
  const [error, setError] = useState("");
  const [version, setVersion] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    let stopped = false,
      timer;
    async function read() {
      try {
        const result = await api(path, "GET", undefined, controller.signal);
        if (!stopped) {
          setData(result);
          setError("");
        }
      } catch (e) {
        if (!stopped && e.code === "session_not_active" && onClosed) {
          setData(null);
          setError(e.message);
          onClosed();
          return;
        }
        if (!stopped) setError(e.message);
      }
      if (!stopped && interval) timer = setTimeout(read, interval);
    }
    if (path) read();
    return () => {
      stopped = true;
      controller.abort();
      clearTimeout(timer);
    };
  }, [path, interval, version, onClosed]);
  const refresh = useCallback(() => setVersion((v) => v + 1), []);
  const notice = error ? (
    <p role="alert">
      {error} <button onClick={refresh}>Retry</button>
    </p>
  ) : path && !data ? (
    <p>Loading…</p>
  ) : null;
  return { data, refresh, notice };
}

export function Form({ children, label, run, confirmText, reset = false }) {
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  async function submit(e) {
    e.preventDefault();
    const form = e.currentTarget;
    if (busy || (confirmText && !confirm(confirmText))) return;
    setBusy(true);
    setMessage("");
    try {
      const result = await run(
        Object.fromEntries(new FormData(form)),
        e.nativeEvent.submitter?.value,
      );
      if (reset) form.reset();
      if (typeof result === "string") setMessage(result);
    } catch (err) {
      setMessage(err.message);
    } finally {
      setBusy(false);
    }
  }
  return (
    <form onSubmit={submit}>
      <fieldset disabled={busy}>
        {children}
        {label && <button>{busy ? "Working…" : label}</button>}
      </fieldset>
      {message && <p role="alert">{message}</p>}
    </form>
  );
}

export function Field({ name, label, type = "text", ...props }) {
  return (
    <label>
      {label || name.replaceAll("_", " ")}
      <input name={name} type={type} required {...props} />
    </label>
  );
}

export function Status({ value }) {
  return <span className={"badge " + value}>{value.replaceAll("_", " ")}</span>;
}
