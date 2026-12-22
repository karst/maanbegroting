import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, expect, test } from "vitest";
import App from "./App";
import i18n from "./lib/i18n";
import { fakeServer, Status } from "./test/server";

const status = (is_initialized: boolean, is_authenticated: boolean, reset_allowed = true) => ({
  is_initialized,
  is_authenticated,
  reset_allowed,
});

const home = {
  "GET /api/auth/me": { locale: "en", is_admin: true },
  "GET /api/accounts": [],
  "GET /api/bank": { is_configured: false, redirect_url: "https://x.test/cb", connections: [] },
  "GET /api/inbox": { transactions: [], discovered_subscriptions: 0, suggested_transfers: 0 },
  "GET /api/dashboard": {
    today: "2026-04-10",
    safe_to_spend: {
      income_cents: 0,
      received_cents: 0,
      expected_income: [],
      spent_cents: 0,
      upcoming_cents: 0,
      saved_cents: 0,
      still_to_save_cents: 0,
      free_cents: 0,
      days_left: 21,
      per_day_cents: 0,
    },
    radar: { price_increases: [], overdue: [], sinking_funds: [] },
    month: [],
  },
};

beforeEach(async () => {
  window.history.replaceState(null, "", "/");
  await i18n.changeLanguage("en");
});

test("first run: the recovery codes stay until the person says they are saved", async () => {
  let ready = false;
  const server = fakeServer({
    ...home,
    "GET /api/auth/status": () => status(ready, ready),
    "POST /api/auth/setup": {
      setup_token: "token",
      totp_secret: "SECRET",
      otpauth_uri: "otpauth://x",
      qr_svg: "<svg/>",
    },
    "POST /api/auth/setup/confirm": () => {
      ready = true;
      return { recovery_codes: ["aaaa-bbbb"] };
    },
  });
  const user = userEvent.setup();
  render(<App />);
  await user.type(await screen.findByLabelText("Password"), "correct horse battery");
  await user.type(screen.getByLabelText("Repeat password"), "something else entirely");
  await user.click(screen.getByRole("button", { name: "Continue" }));
  expect(server.sent("POST /api/auth/setup")).toHaveLength(0);
  expect(screen.getByRole("alert").textContent).toContain("not the same");

  await user.clear(screen.getByLabelText("Repeat password"));
  await user.type(screen.getByLabelText("Repeat password"), "correct horse battery");
  await user.click(screen.getByRole("button", { name: "Continue" }));
  await user.type(await screen.findByLabelText("6-digit code"), "123456");
  await user.click(screen.getByRole("button", { name: "Turn on 2FA" }));
  await screen.findByText("aaaa-bbbb");
  expect(server.sent("POST /api/auth/setup/confirm")).toEqual([
    { setup_token: "token", code: "123456" },
  ]);
  const enter = screen.getByRole("button", { name: "Open the app" }) as HTMLButtonElement;
  expect(enter.disabled).toBe(true);
  await user.click(screen.getByRole("checkbox"));
  await user.click(enter);
  await screen.findByRole("navigation");
});

test("login explains a wrong code and a lockout", async () => {
  let reply = new Status(401, "invalid_credentials");
  fakeServer({
    "GET /api/auth/status": status(true, false),
    "POST /api/auth/login": () => reply,
  });
  const user = userEvent.setup();
  render(<App />);
  await user.type(await screen.findByLabelText("Password"), "x");
  await user.type(screen.getByLabelText("6-digit code"), "000000");
  await user.click(screen.getByRole("button", { name: "Log in" }));
  expect((await screen.findByRole("alert")).textContent).toContain("password or code");
  reply = new Status(429, "too_many_attempts");
  await user.click(screen.getByRole("button", { name: "Log in" }));
  await waitFor(() => expect(screen.getByRole("alert").textContent).toContain("15 minutes"));
});

test("a recovery code can replace the authenticator code", async () => {
  const server = fakeServer({
    "GET /api/auth/status": status(true, false),
    "POST /api/auth/login": new Status(401, "invalid_credentials"),
  });
  const user = userEvent.setup();
  render(<App />);
  await user.type(await screen.findByLabelText("Password"), "pw");
  await user.click(screen.getByRole("button", { name: "Use a recovery code" }));
  await user.type(screen.getByLabelText("Recovery code"), "aaaa-bbbb");
  await user.click(screen.getByRole("button", { name: "Log in" }));
  await waitFor(() =>
    expect(server.sent("POST /api/auth/login")).toEqual([
      { password: "pw", recovery_code: "aaaa-bbbb" },
    ]),
  );
});

test("reset needs the typed word and the checkbox", async () => {
  const server = fakeServer({
    "GET /api/auth/status": status(true, false),
    "POST /api/auth/reset": { ok: true },
  });
  const user = userEvent.setup();
  render(<App />);
  await user.click(await screen.findByRole("button", { name: "Forgot password and 2FA?" }));
  const dialog = within(screen.getByRole("dialog"));
  const erase = dialog.getByRole("button", { name: "Erase everything" }) as HTMLButtonElement;
  await user.type(dialog.getByLabelText("Type RESET"), "reset");
  await user.click(dialog.getByRole("checkbox"));
  expect(erase.disabled).toBe(true);
  await user.clear(dialog.getByLabelText("Type RESET"));
  await user.type(dialog.getByLabelText("Type RESET"), "RESET");
  await user.click(erase);
  await waitFor(() =>
    expect(server.sent("POST /api/auth/reset")).toEqual([
      { confirmation: "RESET", acknowledged: true },
    ]),
  );
});

test("reset is not offered when the server has it switched off", async () => {
  fakeServer({ "GET /api/auth/status": status(true, false, false) });
  render(<App />);
  await screen.findByLabelText("Password");
  expect(screen.queryByRole("button", { name: "Forgot password and 2FA?" })).toBeNull();
});

test("an expired session leads back to the login screen", async () => {
  let loggedIn = true;
  fakeServer({
    ...home,
    "GET /api/auth/status": () => status(true, loggedIn),
    "GET /api/accounts": () => {
      loggedIn = false;
      return new Status(401, "unauthorized");
    },
  });
  render(<App />);
  await screen.findByRole("button", { name: "Log in" });
});

test("the saved language of the account is used and can be switched", async () => {
  const server = fakeServer({
    ...home,
    "GET /api/auth/status": status(true, true),
    "GET /api/auth/me": { locale: "nl", is_admin: true },
    "PATCH /api/auth/me": { locale: "en", is_admin: true },
  });
  const user = userEvent.setup();
  render(<App />);
  await screen.findByRole("link", { name: "Overzicht" });
  await user.click(screen.getAllByRole("button", { name: "English" })[0]!);
  await screen.findByRole("link", { name: "Overview" });
  expect(server.sent("PATCH /api/auth/me")).toEqual([{ locale: "en" }]);
  expect(document.documentElement.lang).toBe("en");
});

test("the result of connecting a bank is shown once", async () => {
  window.history.replaceState(null, "", "/?bank=failed");
  fakeServer({ ...home, "GET /api/auth/status": status(true, true) });
  render(<App />);
  expect((await screen.findAllByText(/bank connection was not completed/i)).length).toBeGreaterThan(0);
  expect(window.location.search).toBe("");
});

test("logging out asks for a login and fetches nothing else", async () => {
  let loggedIn = true;
  const server = fakeServer({
    ...home,
    "GET /api/auth/status": () => status(true, loggedIn),
    "POST /api/auth/logout": () => {
      loggedIn = false;
      return { ok: true };
    },
  });
  const user = userEvent.setup();
  render(<App />);
  await screen.findByText("Welcome");
  await user.click(screen.getByRole("button", { name: "Log out" }));
  await screen.findByRole("button", { name: "Log in" });
  const after = server.calls.slice(server.calls.findIndex((c) => c.key === "POST /api/auth/logout"));
  expect(after.map((c) => c.key)).toEqual(["POST /api/auth/logout", "GET /api/auth/status"]);
});

test("the calculation shows income that still has to come", async () => {
  const safe = {
    ...home["GET /api/dashboard"].safe_to_spend,
    income_cents: 280000,
    received_cents: 180000,
    expected_income: [
      { name: "Employer", date: "2026-04-15", amount_cents: 50000 },
      { name: "Employer", date: "2026-04-22", amount_cents: 50000 },
    ],
    free_cents: 280000,
  };
  fakeServer({
    ...home,
    "GET /api/auth/status": status(true, true),
    "GET /api/accounts": [{ id: 1, name: "Daily" }],
    "GET /api/dashboard": { ...home["GET /api/dashboard"], safe_to_spend: safe },
  });
  render(<App />);
  await screen.findByText("Received this month");
  expect(screen.getAllByText(/Employer, expected/)).toHaveLength(2);
  screen.getByText("€1,800.00");
  expect(screen.queryByText("Rest of your budgeted income")).toBeNull();
});
