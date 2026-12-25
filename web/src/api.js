// One place for every request. The session cookie is httpOnly, so this code
// never sees it: the browser attaches it to same-origin requests itself.

export class ApiError extends Error {
  constructor(status, message) {
    super(message);
    this.status = status;
  }
}

function readableDetail(detail) {
  if (typeof detail === "string") return detail;
  // FastAPI's 422 body is a list of {loc, msg}; show the first one.
  if (Array.isArray(detail) && detail.length) {
    const { loc = [], msg } = detail[0];
    return `${loc.filter((part) => part !== "body").join(" ")}: ${msg}`;
  }
  return "Something went wrong.";
}

export async function api(method, path, body) {
  const response = await fetch(`/api${path}`, {
    method,
    credentials: "same-origin",
    headers: body === undefined ? {} : { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    throw new ApiError(response.status, readableDetail(data.detail));
  }
  return data;
}
