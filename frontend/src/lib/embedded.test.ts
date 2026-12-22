import { afterEach, expect, test, vi } from "vitest";

/** Loads the code as if it runs inside a frame of Home Assistant. */
async function inFrame(answer: () => string | null) {
  const parent = {
    postMessage: vi.fn(() =>
      queueMicrotask(() =>
        window.dispatchEvent(
          new MessageEvent("message", {
            source: parent as unknown as Window,
            data: { type: "maanbegroting:token", token: answer() },
          }),
        ),
      ),
    ),
  };
  vi.stubGlobal("parent", parent);
  vi.resetModules();
  return { ...(await import("./api")), asked: parent.postMessage };
}

afterEach(() => {
  vi.unstubAllGlobals();
  vi.resetModules();
});

const headerOf = (call: unknown[]) =>
  ((call[1] as RequestInit).headers as Record<string, string>).Authorization;

test("in a frame every request carries the session of the panel, and renews it once", async () => {
  let current = "first";
  const { api, asked } = await inFrame(() => current);
  const fetch = vi.fn(async (_url: string, init: RequestInit) =>
    headerOf([_url, init]) === `Bearer ${current}`
      ? new Response("{}", { status: 200 })
      : new Response('{"detail":"unauthorized"}', { status: 401 }),
  );
  vi.stubGlobal("fetch", fetch);
  await api("/plan");
  expect(headerOf(fetch.mock.calls[0]!)).toBe("Bearer first");
  expect(asked).toHaveBeenCalledTimes(1);

  current = "second";
  await Promise.all([api("/plan"), api("/accounts"), api("/energy")]);
  expect(asked).toHaveBeenCalledTimes(2);
  expect(fetch).toHaveBeenCalledTimes(1 + 6);
});

test("without a session it ends, and does not go round in circles", async () => {
  const { api } = await inFrame(() => null);
  const fetch = vi.fn(async () => new Response('{"detail":"unauthorized"}', { status: 401 }));
  vi.stubGlobal("fetch", fetch);
  await expect(api("/plan")).rejects.toMatchObject({ status: 401 });
  expect(fetch.mock.calls.length).toBeLessThanOrEqual(2);
});

test("messages from another window are ignored", async () => {
  const { api } = await inFrame(() => "right");
  const fetch = vi.fn(async (_url: string, _init: RequestInit) => new Response("{}"));
  vi.stubGlobal("fetch", fetch);
  const waiting = api("/plan");
  window.dispatchEvent(
    new MessageEvent("message", {
      source: window,
      data: { type: "maanbegroting:token", token: "wrong" },
    }),
  );
  await waiting;
  expect(headerOf(fetch.mock.calls[0]!)).toBe("Bearer right");
});
