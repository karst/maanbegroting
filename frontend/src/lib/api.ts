import { frameToken, isEmbedded } from "./embedded";

export class ApiError extends Error {
  constructor(
    public status: number,
    public code: string,
    public detail: unknown,
  ) {
    super(code);
  }
}

/** Fired when the server no longer accepts our session. */
export const sessionEnded = new EventTarget();

type Method = "GET" | "POST" | "PUT" | "PATCH" | "DELETE";

export async function api<T>(path: string, method: Method = "GET", body?: unknown): Promise<T> {
  const isForm = body instanceof FormData;
  const send = (token: string | null) =>
    fetch(`/api${path}`, {
      method,
      headers: {
        ...(body && !isForm ? { "Content-Type": "application/json" } : {}),
        ...(isEmbedded ? { Authorization: `Bearer ${token ?? "none"}` } : {}),
      },
      body: isForm ? body : body === undefined ? undefined : JSON.stringify(body),
    });
  let response: Response;
  try {
    const token = isEmbedded ? await frameToken() : null;
    response = await send(token);
    // The session in Home Assistant is short; a new one continues where this one ended.
    if (isEmbedded && response.status === 401) {
      const fresh = await frameToken(token);
      if (fresh) response = await send(fresh);
    }
  } catch {
    throw new ApiError(0, "offline", null);
  }
  const data = await response.json().catch(() => null);
  if (response.ok) return data as T;

  const detail = data?.detail;
  const code = typeof detail === "string" ? detail : (detail?.code ?? `http_${response.status}`);
  if (response.status === 401 && code === "unauthorized") sessionEnded.dispatchEvent(new Event("end"));
  throw new ApiError(response.status, code, detail);
}

export function query(params: Record<string, string | number | boolean | null | undefined>) {
  const used = Object.entries(params).filter(([, v]) => v !== undefined && v !== null && v !== "");
  const text = new URLSearchParams(used.map(([k, v]) => [k, String(v)])).toString();
  return text ? `?${text}` : "";
}
