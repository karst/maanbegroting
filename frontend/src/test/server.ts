import { vi } from "vitest";

type Reply = unknown | ((body: unknown) => unknown);
export class Status {
  constructor(
    public status: number,
    public detail: unknown,
  ) {}
}

/** Replaces the network. Keys look like "GET /api/accounts"; query strings are ignored. */
export function fakeServer(replies: Record<string, Reply>) {
  const calls: { key: string; url: string; body: unknown }[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string, init: RequestInit = {}) => {
      const key = `${init.method ?? "GET"} ${url.split("?")[0]}`;
      const body = typeof init.body === "string" ? JSON.parse(init.body) : init.body;
      calls.push({ key, url, body });
      if (!(key in replies)) throw new Error(`no reply for ${key}`);
      const reply = replies[key];
      const value = typeof reply === "function" ? reply(body) : reply;
      if (value instanceof Status) {
        return new Response(JSON.stringify({ detail: value.detail }), { status: value.status });
      }
      return new Response(JSON.stringify(value), { status: 200 });
    }),
  );
  return { calls, sent: (key: string) => calls.filter((c) => c.key === key).map((c) => c.body) };
}
