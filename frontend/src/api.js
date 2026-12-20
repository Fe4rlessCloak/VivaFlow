export async function api(path, method = "GET", body, signal) {
  const token = sessionStorage.getItem("vf.token");
  const headers = {};
  if (token) headers.Authorization = "Bearer " + token;
  if (body !== undefined && !(body instanceof FormData)) {
    headers["Content-Type"] = "application/json";
    body = JSON.stringify(body);
  }
  const response = await fetch("/api/v1" + path, {
    method,
    headers,
    body,
    signal,
  });
  if (response.status === 204) return null;
  if (response.ok && response.headers.get("content-type")?.includes("text/csv"))
    return response.blob();
  const data = await response.json().catch(() => null);
  if (!response.ok || !data) {
    if (
      response.status === 401 &&
      token &&
      token === sessionStorage.getItem("vf.token")
    )
      window.dispatchEvent(new Event("expired"));
    const error = data?.error;
    const details = error?.details;
    const detailMessages = Array.isArray(details)
      ? details.map((x) => x.msg).join(" ")
      : "";
    throw Object.assign(
      new Error(
        detailMessages ||
          error?.message ||
          "Cannot reach VivaFlow. Check the API on port 8000.",
      ),
      { status: response.status, code: error?.code, details },
    );
  }
  return data;
}

export function optional(error) {
  if (error.status === 404) return null;
  throw error;
}

export function date(value) {
  return value
    ? new Date(value).toLocaleString("en-GB", {
        dateStyle: "medium",
        timeStyle: "short",
      })
    : "—";
}
