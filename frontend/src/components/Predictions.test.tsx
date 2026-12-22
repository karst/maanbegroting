import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { renderWithApp } from "../test/render";
import { fakeServer } from "../test/server";
import { Predictions } from "./Predictions";

beforeEach(() => vi.useFakeTimers({ toFake: ["Date"], now: new Date("2026-12-22T12:00:00") }));
afterEach(() => vi.useRealTimers());

const pay = {
  kind: "income",
  source: "income:employer",
  name: "Employer",
  date: "2026-12-23",
  amount_cents: 50000,
  is_late: false,
  account_id: 1,
  subscription_id: null,
  category_id: 5,
  rhythm: "weekly",
  is_internal: false,
  awaits_statement: false,
};
const music = {
  ...pay,
  kind: "charge",
  source: "subscription:3",
  name: "Music",
  date: "2026-12-15",
  amount_cents: -1099,
  is_late: true,
  account_id: 2,
  category_id: null,
  rhythm: "monthly",
};
const accounts = [
  { id: 1, account_type: "personal" },
  { id: 2, account_type: "joint" },
];
const groups = [{ id: 1, categories: [{ id: 5, key: "salary", custom_name: null }] }];
const removed = { id: 9, name: "Gym", date: "2026-12-28", amount_cents: -2500 };

test("shows what is still expected and what is late", async () => {
  fakeServer({
    "GET /api/predictions": { items: [music, pay], dismissed: [], history: {} },
    "GET /api/accounts": accounts,
    "GET /api/categories": groups,
  });
  renderWithApp(<Predictions period="2026-12" accountType={null} />);
  await screen.findByText("Employer");
  screen.getByText("+€500.00");
  screen.getByText("Expected 23 Dec");
  screen.getByText("Expected 15 Dec, not seen yet");
});

test("hiding is remembered", async () => {
  fakeServer({
    "GET /api/predictions": { items: [music, pay], dismissed: [], history: {} },
    "GET /api/accounts": accounts,
    "GET /api/categories": groups,
  });
  const user = userEvent.setup();
  const first = renderWithApp(<Predictions period="2026-12" accountType={null} />);
  await user.click(await screen.findByRole("button", { name: "Still expected this month" }));
  expect(screen.queryByText("Employer")).toBeNull();
  first.unmount();
  renderWithApp(<Predictions period="2026-12" accountType={null} />);
  await user.click(await screen.findByRole("button", { name: /Still expected this month\s*2/ }));
  await screen.findByText("Employer");
});

test("one prediction can be removed", async () => {
  const server = fakeServer({
    "GET /api/predictions": { items: [music, pay], dismissed: [], history: {} },
    "GET /api/accounts": accounts,
    "GET /api/categories": groups,
    "POST /api/predictions/dismissed": removed,
  });
  const user = userEvent.setup();
  renderWithApp(<Predictions period="2026-12" accountType={null} />);
  await user.click(
    await screen.findByRole("button", { name: "Employer on 23 Dec is not happening" }),
  );
  await waitFor(() =>
    expect(server.sent("POST /api/predictions/dismissed")).toEqual([
      { source: "income:employer", date: "2026-12-23" },
    ]),
  );
});

test("a removed prediction can be put back", async () => {
  const server = fakeServer({
    "GET /api/predictions": { items: [], dismissed: [removed], history: {} },
    "GET /api/accounts": accounts,
    "GET /api/categories": groups,
    "DELETE /api/predictions/dismissed/9": { ok: true },
  });
  const user = userEvent.setup();
  renderWithApp(<Predictions period="2026-12" accountType={null} />);
  await user.click(await screen.findByText("1 removed"));
  await user.click(screen.getByRole("button", { name: "Put back Gym" }));
  await waitFor(() => expect(server.sent("DELETE /api/predictions/dismissed/9")).toHaveLength(1));
});

test("follows the account filter", async () => {
  fakeServer({
    "GET /api/predictions": { items: [music, pay], dismissed: [removed], history: {} },
    "GET /api/accounts": accounts,
    "GET /api/categories": groups,
  });
  renderWithApp(<Predictions period="2026-12" accountType="joint" />);
  await screen.findByText("Music");
  expect(screen.queryByText("Employer")).toBeNull();
});

const payment = {
  id: 40,
  account_id: 1,
  booked_on: "2026-12-16",
  amount_cents: 51000,
  counterparty_name: "Employer",
  counterparty_iban: null,
  description: "",
  category_id: 5,
  category_key: "salary",
  category_name: null,
  subscription_id: null,
  essentiality: "unknown",
  user_note: null,
  is_internal_transfer: false,
  transfer_account_id: null,
  documents: [],
};

test("each prediction shows its category", async () => {
  fakeServer({
    "GET /api/predictions": { items: [music, pay], dismissed: [], history: {} },
    "GET /api/accounts": accounts,
    "GET /api/categories": groups,
  });
  renderWithApp(<Predictions period="2026-12" accountType={null} />);
  await screen.findByRole("button", { name: /Employer\s*Salary\s*Expected 23 Dec/ });
  screen.getByRole("button", { name: /Music\s*No category/ });
});

test("opening a prediction shows the payments behind it", async () => {
  fakeServer({
    "GET /api/predictions": {
      items: [music, pay],
      dismissed: [],
      history: { "income:employer": [payment] },
    },
    "GET /api/accounts": accounts,
    "GET /api/categories": groups,
  });
  const user = userEvent.setup();
  renderWithApp(<Predictions period="2026-12" accountType={null} />);
  await user.click(await screen.findByRole("button", { name: /Employer\s*Salary/ }));
  screen.getByText(/comes in every week/);
  screen.getByText("16 Dec");
  screen.getByText("+€510.00");
  await user.click(screen.getByRole("button", { name: "Close" }));
  await user.click(screen.getByRole("button", { name: /Music\s*No category/ }));
  screen.getByText(/No payments have been found/);
});

test("a later month asks for that month and names it", async () => {
  const server = fakeServer({
    "GET /api/predictions": { items: [{ ...pay, date: "2027-01-06" }], dismissed: [], history: {} },
    "GET /api/accounts": accounts,
    "GET /api/categories": groups,
  });
  renderWithApp(<Predictions period="2027-01" accountType={null} />);
  await screen.findByText("Expected in January 2027");
  expect(server.calls.some((c) => c.url.endsWith("/predictions?period=2027-01"))).toBe(true);
});

test("a later month without predictions says so", async () => {
  fakeServer({
    "GET /api/predictions": { items: [], dismissed: [], history: {} },
    "GET /api/accounts": accounts,
    "GET /api/categories": groups,
  });
  renderWithApp(<Predictions period="2027-01" accountType={null} />);
  await screen.findByText("Nothing predicted for this month");
});

test("the latest day is on top, as with the transactions", async () => {
  fakeServer({
    "GET /api/predictions": { items: [music, pay], dismissed: [], history: {} },
    "GET /api/accounts": accounts,
    "GET /api/categories": groups,
  });
  renderWithApp(<Predictions period="2026-12" accountType={null} />);
  await screen.findByText("Employer");
  const rows = screen.getAllByRole("listitem").map((row) => row.textContent);
  expect(rows[0]).toContain("23 Dec");
  expect(rows[1]).toContain("15 Dec");
});

test("a coming credit card charge shows the purchases it pays for", async () => {
  const charge = {
    ...music,
    source: "card:1",
    name: "Card charge",
    date: "2027-01-05",
    is_late: false,
    rhythm: "card_so_far",
    is_internal: true,
  };
  fakeServer({
    "GET /api/predictions": {
      items: [charge],
      dismissed: [],
      history: { "card:1": [{ ...payment, counterparty_name: "Bike shop", amount_cents: -900 }] },
    },
    "GET /api/accounts": accounts,
    "GET /api/categories": groups,
  });
  const user = userEvent.setup();
  renderWithApp(<Predictions period="2027-01" accountType={null} />);
  await user.click(
    await screen.findByRole("button", { name: /Card charge\s*Credit card, already counted/ }),
  );
  screen.getByText("Pays for these purchases");
  screen.getByText("Bike shop");
  screen.getByText(/not taken off again/);
});

test("a past month shows what still waits for a statement", async () => {
  fakeServer({
    "GET /api/predictions": {
      items: [{ ...music, date: "2026-11-20", is_late: false, awaits_statement: true }],
      dismissed: [],
      history: {},
    },
    "GET /api/accounts": accounts,
    "GET /api/categories": groups,
  });
  renderWithApp(<Predictions period="2026-11" accountType={null} />);
  await screen.findByText("Waiting for your credit card statement");
  screen.getByText("Expected 20 Nov, shown once your statement is in");
});
